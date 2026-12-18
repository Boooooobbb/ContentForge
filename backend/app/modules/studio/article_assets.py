"""Durable article images. Only copy URLs from verified reports and generated images."""

import asyncio
import base64
import hashlib
import os
import re
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from io import BytesIO

import httpx
from fastapi import HTTPException, Request
from PIL import Image
from sqlalchemy import delete, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.model_settings import public_https_client
from app.core.models import Article, ArticleImage, FinalSnapshot, RuntimeKV, utcnow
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
        if self.files or self.existing:
            # An editor can remove the last reference while another angle is still writing.
            self.existing = stored_keys(db, article_id)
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


_PATH = re.compile(r"/api/v1/studio/articles/(\d+)/(assets/[0-9a-f]{64}|images/[\w-]+)")
_LOCAL = re.compile(
    r"!\[[^\]\r\n]*\]\((?:https?://[^/\s]+)?" + _PATH.pattern + r"(?:[?#][^\s)]*)?\)"
)


def references(article_id: int, body: str) -> set[str]:
    return {m[2] for m in _LOCAL.finditer(body) if m[1] == str(article_id)}


def _file(db: Session, article_id: int, ref: str) -> ArticleImage | RuntimeKV | None:
    kind, name = ref.split("/")
    if kind == "assets":
        return db.get(ArticleImage, (article_id, name))
    return db.get(RuntimeKV, f"ai_image:{article_id}:{name}")


def draft_references(article_id: int, body: str, variants: list[dict]) -> set[str]:
    refs = references(article_id, body)
    for variant in variants:
        refs.update(references(article_id, variant["content_markdown"]))
    return refs


def release(
    db: Session, article_id: int, candidates: set[str], current: str, variants: list[dict],
    *, allow_undo: bool,
) -> set[str]:
    """Only remove detached files from the supplied draft. Never sweep uninserted gallery items."""
    if not candidates:
        return set()
    removed = candidates - draft_references(article_id, current, variants)
    if not removed:
        return set()

    gallery = db.get(RuntimeKV, f"studio_images:{article_id}", populate_existing=True)
    items = gallery.value.get("items", []) if gallery else []
    discarded = [
        item for item in items if isinstance(item, dict)
        and references(article_id, f"![]({item.get('image_url', '')})") & removed
    ]
    if discarded and gallery:
        gallery.value = {"items": [i for i in items if i not in discarded]}
        gallery.updated_at = utcnow()

    if allow_undo and len(removed) == 1:
        ref = next(iter(removed))
        row = _file(db, article_id, ref)
        if row:
            # Undo bytes live only in the browser. Keep enough metadata to verify
            # a restore without allowing the endpoint to accept arbitrary uploads.
            binary = isinstance(row, ArticleImage)
            data = row.data if binary else base64.b64decode(row.value["data"])
            db.merge(RuntimeKV(key=f"studio_image_undo:{article_id}", value={
                "ref": ref, "digest": hashlib.sha256(data).hexdigest(),
                "mime": row.mime if binary else None, "gallery": discarded,
            }, updated_at=utcnow()))
    # A full rewrite can detach many large images. Delete by key without reading the blobs.
    assets = [ref.removeprefix("assets/") for ref in removed if ref.startswith("assets/")]
    generated = [
        f"ai_image:{article_id}:{ref.removeprefix('images/')}"
        for ref in removed if ref.startswith("images/")
    ]
    if assets:
        db.execute(delete(ArticleImage).where(
            ArticleImage.article_id == article_id, ArticleImage.key.in_(assets),
        ))
    if generated:
        db.execute(delete(RuntimeKV).where(RuntimeKV.key.in_(generated)))
    return removed


def hold_asset(db: Session, article_id: int, url: str) -> None:
    """Standalone uploads and AI gallery files can precede a Markdown save."""
    db.merge(RuntimeKV(key=f"image_hold:{article_id}:{key(url)}", value={}, updated_at=utcnow()))


def clean_unused(db: Session, now: datetime) -> int:
    """Called under the daily write lock. Never load image bytes during the scan."""
    cutoff = now - timedelta(hours=24)
    keep: dict[int, set[str]] = defaultdict(set)
    candidates: dict[int, set[str]] = defaultdict(set)

    def protect(body: str | None) -> None:
        # Include pasted links, HTML and files owned by another article.
        for match in _PATH.finditer(body or ""):
            keep[int(match[1])].add(match[2])

    for column in (Article.content_markdown, FinalSnapshot.body):
        for body in db.scalars(select(column)):
            protect(body)
    for row in db.scalars(select(RuntimeKV).where(
        RuntimeKV.key.startswith("studio_variants:", autoescape=True)
        | RuntimeKV.key.startswith("studio_images:", autoescape=True)
    )):
        kind, owner = row.key.split(":", 1)
        if not owner.isdecimal():
            continue
        # An unrecognized legacy state must never turn into a mass deletion.
        if not isinstance(row.value, dict) or not isinstance(row.value.get("items"), list):
            return 0
        if any(not isinstance(item, dict) for item in row.value["items"]):
            return 0
        updated = row.updated_at
        if updated.tzinfo is None:
            updated = updated.replace(tzinfo=UTC)
        if kind == "studio_variants":
            for item in row.value["items"]:
                protect(item.get("content_markdown", ""))
            if updated > cutoff:
                keep[int(owner)].update(row.value.get("pending_images") or [])
        else:
            for item in row.value["items"]:
                try:
                    created = datetime.fromisoformat(item.get("created_at", ""))
                    if created.tzinfo is None:
                        created = created.replace(tzinfo=UTC)
                except (TypeError, ValueError):
                    created = updated
                if created > cutoff:
                    protect(item.get("image_url", ""))

    holds = RuntimeKV.key.startswith("image_hold:", autoescape=True)
    db.execute(delete(RuntimeKV).where(holds, RuntimeKV.updated_at <= cutoff))
    for name in db.scalars(select(RuntimeKV.key).where(holds)):
        _, owner, digest = name.split(":")
        keep[int(owner)].add(f"assets/{digest}")
    for aid, digest in db.execute(select(ArticleImage.article_id, ArticleImage.key)):
        candidates[aid].add(f"assets/{digest}")
    for name in db.scalars(select(RuntimeKV.key).where(
        RuntimeKV.key.startswith("ai_image:", autoescape=True), RuntimeKV.updated_at <= cutoff,
    )):
        match = re.fullmatch(r"ai_image:(\d+):([\w-]+)", name)
        if match:
            candidates[int(match[1])].add(f"images/{match[2]}")

    return sum(len(release(db, aid, refs - keep[aid], "", [], allow_undo=False))
               for aid, refs in candidates.items())


def restore(db: Session, article_id: int, body: str, data: bytes) -> None:
    record = db.get(RuntimeKV, f"studio_image_undo:{article_id}", populate_existing=True)
    meta = record.value if record else {}
    if (not record or meta["ref"] not in references(article_id, body)
            or meta["digest"] != hashlib.sha256(data).hexdigest()):
        raise HTTPException(409, "图片已变化，无法撤销这次操作。")
    ref = meta["ref"]
    kind, name = ref.split("/")
    if not _file(db, article_id, ref):
        if kind == "assets":
            db.add(ArticleImage(article_id=article_id, key=name, mime=meta["mime"], data=data))
        else:
            db.add(RuntimeKV(key=f"ai_image:{article_id}:{name}",
                             value={"data": base64.b64encode(data).decode("ascii")}))
    if meta["gallery"]:
        gallery = db.get_one(RuntimeKV, f"studio_images:{article_id}", populate_existing=True)
        gallery.value = {"items": [*meta["gallery"], *gallery.value["items"]]}
        gallery.updated_at = utcnow()
    db.delete(record)
    db.flush()
