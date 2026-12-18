"""Match AIHOT illustrations to prose before removing internal evidence markers."""

import asyncio
import base64
import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Any
from urllib.parse import unquote, urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.draft_quality import strip_trace_footer, without_sources
from app.core.image_gen import image_mime
from app.core.models import Material, ReportImages


@dataclass(frozen=True)
class ReportImage:
    material_id: int
    title: str
    url: str
    alt: str = ""
    thumbnail: str = ""


def selected_images(
    db: Session, materials: list[Material], image_ids: list[str]
) -> list[ReportImage]:
    reports = {m.id: m for m in materials if "AIHOT 报道" in (m.tags or [])}
    available: dict[str, ReportImage] = {}
    if reports:
        rows = db.scalars(select(ReportImages).where(ReportImages.material_id.in_(reports.keys())))
        for row in rows:
            report = reports[row.material_id]
            if row.report_url != report.url:
                continue
            for key, value in row.images.items():
                # Existing drafts stored only the original URL, without AIHOT's alt text.
                info = {"url": value} if isinstance(value, str) else value
                available[key] = ReportImage(
                    report.id, report.title, info["url"], info.get("alt", ""), info.get("thumbnail", "")
                )
    if any(key not in available for key in image_ids):
        raise HTTPException(409, "所选图片已变化，请在参考素材中重新选图。")
    if not image_ids:
        return list(available.values())
    unique = {}
    for key in image_ids:
        image = available[key]
        unique.setdefault(image.url, image)
    return list(unique.values())


async def read_preview(client: httpx.AsyncClient, thumbnail: str, limit: int) -> bytes:
    if not thumbnail.startswith("https://aihot.news/api/img-proxy?"):
        return b""
    try:
        async with asyncio.timeout(8), client.stream("GET", thumbnail) as resp:
            resp.raise_for_status()
            data = bytearray()
            async for chunk in resp.aiter_bytes(chunk_size=65536):
                if len(data) + len(chunk) > limit:
                    return b""
                data.extend(chunk)
            return bytes(data)
    except (httpx.HTTPError, httpx.InvalidURL, TimeoutError):
        return b""


async def vision_parts(images: list[ReportImage], materials: list[Material]) -> list[dict[str, Any]]:
    """Fetch the signed AIHOT previews once for all variants. Never fetch arbitrary origins."""
    if not images:
        return []
    refs = {m.id: i for i, m in enumerate(materials, 1)}
    limit = asyncio.Semaphore(4)
    # Share the inline byte budget across all picks and reuse the parts for every draft.
    per_image = min(3_000_000, 9_000_000 // len(images))

    async def load(image: ReportImage) -> str:
        async with limit:
            data = await read_preview(client, image.thumbnail, per_image)
        mime = image_mime(data)
        # A stale proxy link can still have a working original at the publisher.
        return f"data:{mime};base64,{base64.b64encode(data).decode('ascii')}" if mime else image.url

    async with httpx.AsyncClient(follow_redirects=False, timeout=6) as client:
        urls = await asyncio.gather(*(load(image) for image in images))
    parts = []
    for i, (image, url) in enumerate(zip(images, urls, strict=True), 1):
        label = f"配图标记 {{{{CF_IMAGE_{i}}}}}，来自素材 {refs[image.material_id]}"
        parts.append({"type": "text", "text": label})
        parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


_MARKER = re.compile(r"\{\{\s*CF_IMAGE_(\d{1,6})\s*\}\}", re.IGNORECASE)
_MODEL_IMAGE = re.compile(r"!\[[^\]\n]*\]\([^\n)]*\)|<img\b[^>]*>", re.IGNORECASE)


def layout_selected_images(
    markdown: str, citations: list[dict[str, Any]], images: list[ReportImage]
) -> tuple[str, int]:
    """Resolve model positions to trusted originals. Match only omitted images locally."""
    used: set[int] = set()
    fence = ""
    lines = []
    for line in strip_trace_footer(markdown).splitlines():
        code = re.match(r"^ {0,3}(`{3,}|~{3,})", line)
        if fence or code:
            if code and (not fence or code[1].startswith(fence)):
                fence = "" if fence else code[1]
            lines.append(_MARKER.sub("", line))
            continue
        line = _MODEL_IMAGE.sub("", line)
        markers = _MARKER.findall(line)
        text = _MARKER.sub("", line).rstrip() if markers else line
        if text or (not markers and (not lines or lines[-1])):
            lines.append(text)
        for marker in markers:
            index = int(marker) - 1
            if 0 <= index < len(images) and index not in used:
                used.add(index)
                if lines and lines[-1]:
                    lines.append("")
                lines.extend([f"![]({images[index].url})", ""])
    missing = [img for i, img in enumerate(images) if i not in used]
    body = "\n".join(lines).strip()
    return insert_images(body, citations, missing), len(missing)


def _terms(text: str) -> set[str]:
    """English product names and overlapping Chinese bigrams, without a tokenizer service."""
    text = text.casefold()
    terms = set(re.findall(r"[a-z][a-z0-9]{2,}|\d{2,}", text))
    for word in re.findall(r"[\u3400-\u9fff]+", text):
        terms.update(word[i : i + 2] for i in range(len(word) - 1))
    return terms - {"the", "and", "for", "with", "image", "png", "jpg", "webp", "一个", "可以"}


def _paragraphs(blocks: list[str]) -> dict[int, set[str]]:
    result = {}
    fence = None
    for i, block in enumerate(blocks):
        in_code = bool(fence)
        for marker in re.findall(r"^ {0,3}(`{3,}|~{3,})", block, re.MULTILINE):
            in_code = True
            if not fence:
                fence = marker
            elif marker.startswith(fence):
                fence = None
        if not in_code and block.strip() and not block.lstrip().startswith(("#", "![", "---")):
            result[i] = _terms(without_sources(block))
    return result


def insert_images(
    markdown: str,
    citations: list[dict[str, Any]],
    images: list[ReportImage],
    *,
    automatic: bool = False,
) -> str:
    if not images:
        return without_sources(markdown)
    refs = {c["material_id"]: c["ref_index"] for c in citations}
    # Keep paragraph separators intact. Remove the bibliography before choosing positions.
    blocks = re.split(r"(\r?\n[ \t]*\r?\n(?:[ \t]*\r?\n)*)", strip_trace_footer(markdown))
    paragraphs = _paragraphs(blocks)
    ranked = []
    for image in images:
        filename = unquote(urlsplit(image.url).path.rsplit("/", 1)[-1])
        if automatic and re.search(
            r"\b(?:logo|avatar|favicon|qrcode)\b|二维码|头像",
            (image.alt + " " + filename).replace("_", " "),
            re.IGNORECASE,
        ):
            continue
        description = _terms(image.alt + " " + filename)
        title = _terms(image.title)
        ref = refs.get(image.material_id)
        for i, terms in paragraphs.items():
            score = 5 * len(terms & description) + min(6, len(terms & title))
            if ref and f"[{ref}]" in blocks[i]:
                score += 6
            if score >= 2 or not automatic:
                ranked.append((score, i, image))

    placements: dict[int, list[str]] = defaultdict(list)
    used: set[str] = set()
    sources: set[int] = set()

    def place(index: int, image: ReportImage) -> None:
        placements[index].append(f"![]({image.url})")
        used.add(image.url)
        sources.add(image.material_id)

    if automatic:
        # Prefer specific captions, then the supporting report. Space images across the draft.
        for _, index, image in sorted(ranked, key=lambda row: -row[0]):
            if image.url in used or any(abs(index - other) < 4 for other in placements):
                continue
            if image.material_id in sources and not image.alt:
                continue
            place(index, image)
            if len(used) == 3:
                break
    else:
        for image in images:
            if image.url in used:
                continue
            matches = [(score, i) for score, i, candidate in ranked if candidate == image]
            _, index = max(
                matches,
                key=lambda pair: (pair[0], -len(placements.get(pair[1], []))),
                default=(0, len(blocks) - 1),
            )
            place(index, image)

    for index, links in placements.items():
        blocks[index] += "\n\n" + "\n\n".join(links)
    return without_sources("".join(blocks))
