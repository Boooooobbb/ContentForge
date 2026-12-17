"""Durable article images. Only copy URLs from verified reports and generated images."""

import asyncio
import hashlib
import os
import re
from io import BytesIO

import httpx
from fastapi import HTTPException, Request
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.model_settings import public_https_client
from app.core.models import ArticleImage
from app.modules.studio.report_images import read_preview

_MAX_BYTES = 12_000_000
_MAX_STORED = 3_900_000
_IMAGE = re.compile(r"(!\[[^\]\r\n]*\]\()(https://[^\s<>\"]+)(\))(?=[ \t]*\r?$)", re.MULTILINE)
_MIME = {"PNG": "image/png", "JPEG": "image/jpeg", "WEBP": "image/webp", "GIF": "image/gif"}
File = tuple[str, bytes]


def origin(request: Request) -> str:
    host = os.getenv("VERCEL_PROJECT_PRODUCTION_URL")
    if host and os.getenv("VERCEL_ENV") == "production":
        return "https://" + host
    return str(request.base_url).rstrip("/")


def key(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def address(base: str, article_id: int, url: str) -> str:
    return f"{base}/api/v1/studio/articles/{article_id}/assets/{key(url)}"


def _validate(data: bytes) -> File | None:
    try:
        with Image.open(BytesIO(data), formats=[*_MIME, "AVIF"]) as image:
            if image.width * image.height > 25_000_000:
                return None
            image.load()
            if image.format in _MIME and len(data) <= _MAX_STORED:
                return _MIME[image.format], data
            # Large originals must fit the serverless response limit.
            if getattr(image, "is_animated", False):
                return None
            image.thumbnail((3200, 3200))
            out = BytesIO()
            image.save(out, "WEBP", quality=90)
            if out.tell() <= _MAX_STORED:
                return "image/webp", out.getvalue()
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError):
        pass
    return None


async def fetch_image(url: str, thumbnail: str = "") -> File | None:
    # Try the publisher first; a signed AIHOT preview can still work if the original fails.
    try:
        target = httpx.URL(url)
        if target.scheme == "https" and target.host and not target.userinfo and target.port in (None, 443):
            async with (
                asyncio.timeout(10), public_https_client(7) as client,
                client.stream("GET", target, headers={"Accept": "image/png,image/jpeg,image/webp,image/*"}) as resp,
            ):
                resp.raise_for_status()
                buf = bytearray()
                async for chunk in resp.aiter_bytes(65536):
                    if len(buf) + len(chunk) > _MAX_BYTES:
                        raise ValueError
                    buf.extend(chunk)
            valid = await run_in_threadpool(_validate, bytes(buf))
            if valid:
                return valid
    except (HTTPException, TimeoutError, ValueError, httpx.InvalidURL, httpx.HTTPError):
        pass
    if thumbnail.startswith("https://aihot.news/api/img-proxy?"):
        async with httpx.AsyncClient(follow_redirects=False, timeout=7) as client:
            data = await read_preview(client, thumbnail, _MAX_BYTES)
        if data:
            return await run_in_threadpool(_validate, data)
    return None


def stored_keys(db: Session, article_id: int) -> set[str]:
    return set(db.scalars(select(ArticleImage.key).where(ArticleImage.article_id == article_id)))


class ImageBatch:
    """Download outside the article lock, then commit files and Markdown together."""

    def __init__(self, base: str, sources: dict[str, str], existing: set[str] | None = None):
        self.base = base
        self.sources = sources
        self.existing = existing or set()
        self.files: dict[str, File | None] = {}

    async def prepare(self, bodies: list[str]) -> None:
        urls = dict.fromkeys(m[2] for body in bodies for m in _IMAGE.finditer(body))
        pending = [url for url in urls if url in self.sources
                   and url not in self.files and key(url) not in self.existing]
        semaphore = asyncio.Semaphore(4)

        async def load(url: str) -> None:
            async with semaphore:
                self.files[url] = await fetch_image(url, self.sources[url])

        await asyncio.gather(*(load(url) for url in pending[:24]))

    def persist(self, db: Session, article_id: int) -> dict[str, str]:
        if self.files:
            self.existing.update(stored_keys(db, article_id))
        for url, item in self.files.items():
            digest = key(url)
            if item and digest not in self.existing:
                mime, data = item
                db.add(ArticleImage(article_id=article_id, key=digest, mime=mime, data=data))
                self.existing.add(digest)
        self.files.clear()
        return {url: address(self.base, article_id, url) for url in self.sources
                if key(url) in self.existing}


def replace(body: str, links: dict[str, str]) -> str:
    return _IMAGE.sub(lambda m: m[1] + links.get(m[2], m[2]) + m[3], body)


def has_external_images(body: str | None) -> bool:
    return any("/api/v1/studio/articles/" not in m[2] for m in _IMAGE.finditer(body or ""))
