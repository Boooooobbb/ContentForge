"""Compare AIHOT report previews in one multimodal request, retaining only verified originals."""

import asyncio
import base64
import hashlib
import time
from collections import OrderedDict
from dataclasses import dataclass
from io import BytesIO
from itertools import zip_longest
from typing import Any

import httpx
from fastapi import HTTPException, Response
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.llm import get_llm_client
from app.modules.sources import stories
from app.modules.studio.report_images import read_preview
from app.modules.studio.schemas import ImageRecommendationRequest

_MAX_IMAGES = 144


def _tile(data: bytes) -> Image.Image | None:
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF", "AVIF"]) as image:
            if min(image.size) < 80 or image.width * image.height > 16_000_000:
                return None
            image.thumbnail((312, 200))
            return ImageOps.exif_transpose(image).convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, KeyError):
        return None


def _sheets(tiles: list[Image.Image]) -> list[str]:
    # Keep small sets legible and fit larger sets into fewer vision inputs.
    cols, width, height = (3, 320, 232) if len(tiles) <= 12 else (4, 256, 192)
    page = cols * 4
    font = ImageFont.load_default(size=20)
    result = []
    for start in range(0, len(tiles), page):
        group = tiles[start : start + page]
        canvas = Image.new(
            "RGB",
            (min(cols, len(group)) * width, ((len(group) + cols - 1) // cols) * height),
            "white",
        )
        draw = ImageDraw.Draw(canvas)
        for i, tile in enumerate(group):
            x, y = i % cols * width, i // cols * height
            tile.thumbnail((width - 8, height - 32))
            draw.rectangle((x, y, x + width - 2, y + 25), fill="#143536")
            draw.text((x + 8, y + 1), str(start + i + 1), font=font, fill="white")
            pos = x + (width - tile.width) // 2, y + (height + 26 - tile.height) // 2
            canvas.paste(tile, pos, tile)
        buf = BytesIO()
        canvas.save(buf, format="JPEG", quality=80)
        result.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    return result


@dataclass
class Gallery:
    counts: dict[str, int]
    copies: list[list[dict[str, Any]]]
    sheets: list[str]


# Cache only public AIHOT inputs. No writing context, provider or AI output crosses requests.
_cache: OrderedDict[str, tuple[float, Gallery]] = OrderedDict()
_pending: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Task[Gallery]] = {}


async def _build_gallery(event: dict[str, Any]) -> Gallery:
    reports = event["reports"]
    report_limit, download_limit, decode_limit = (
        asyncio.Semaphore(9),
        asyncio.Semaphore(12),
        asyncio.Semaphore(3),
    )
    downloads = {}

    async def preview(item):
        try:
            async with asyncio.timeout_at(deadline), download_limit:
                data = await read_preview(client, item["thumbnail"], 5_000_000)
                if data:
                    async with decode_limit:
                        return await run_in_threadpool(_tile, data)
        except TimeoutError:
            pass
        return None

    def schedule(item):
        url = item["url"]
        if url not in downloads:
            downloads[url] = tasks.create_task(preview(item))

    async def collect(report):
        try:
            async with asyncio.timeout_at(report_deadline), report_limit:
                detail = await stories.brief(report["key"])
        except (HTTPException, TimeoutError):
            return None
        group = [
            {**img, "reportKey": report["key"], "source": report["source"]}
            for img in detail["images"]
        ]
        # These first rows always fit the round-robin budget, even if every outlet has photos.
        for item in group[: _MAX_IMAGES // len(reports)]:
            schedule(item)
        return group

    now = asyncio.get_running_loop().time()
    report_deadline, deadline = now + 22, now + 38
    async with (
        httpx.AsyncClient(timeout=6, follow_redirects=False) as client,
        asyncio.TaskGroup() as tasks,
    ):
        groups = await asyncio.gather(*(collect(r) for r in reports))
        by_url: dict[str, list[dict[str, Any]]] = {}
        for row in zip_longest(*(group for group in groups if group)):
            for item in row:
                if item:
                    by_url.setdefault(item["url"], []).append(item)
        candidates = list(by_url.values())[:_MAX_IMAGES]
        for copies in candidates:
            schedule(copies[0])

    tiles, unique = [], {}
    skipped = len(by_url) - len(candidates)
    for copies in candidates:
        tile = downloads[copies[0]["url"]].result()
        if tile is None:
            skipped += 1
            continue
        digest = hashlib.sha256(tile.tobytes()).digest()
        if digest not in unique:
            unique[digest] = []
            tiles.append(tile)
        unique[digest].extend(copies)

    read = len(reports) - groups.count(None)
    counts = {
        "report_count": read,
        "image_count": len(tiles),
        "skipped_reports": max(len(reports), event["report_count"]) - read,
        "skipped_images": skipped,
    }
    sheets = await run_in_threadpool(_sheets, tiles) if tiles else []
    return Gallery(counts, list(unique.values()), sheets)


async def _gallery(material_id: int, event: dict[str, Any]) -> Gallery:
    signature = ",".join(r["key"] for r in event["reports"])
    key = f"{material_id}:{signature}"
    entry = _cache.get(key)
    if entry and entry[0] > time.monotonic():
        _cache.move_to_end(key)
        return entry[1]
    pending = (asyncio.get_running_loop(), key)

    async def build():
        try:
            gallery = await _build_gallery(event)
            if gallery.sheets:
                partial = gallery.counts["skipped_images"] or gallery.counts["skipped_reports"]
                _cache[key] = (time.monotonic() + (30 if partial else 180), gallery)
                _cache.move_to_end(key)
                if len(_cache) > 8:
                    _cache.popitem(last=False)
            return gallery
        finally:
            _pending.pop(pending, None)

    if pending not in _pending:
        _pending[pending] = asyncio.create_task(build())
    return await asyncio.shield(_pending[pending])


async def prepare(db: Session, material_id: int) -> dict[str, int]:
    event = await stories.story(db, material_id)
    return (await _gallery(material_id, event)).counts


async def recommend(
    db: Session,
    material_id: int,
    payload: ImageRecommendationRequest,
    response: Response | None = None,
) -> dict[str, Any]:
    start = time.monotonic()
    event = await stories.story(db, material_id)
    gallery = await _gallery(material_id, event)
    ready = time.monotonic()
    picks = []
    result = {"items": picks, **gallery.counts}
    if not gallery.sheets:
        return result

    primary = {r["key"] for r in event["reports"] if r["primary"]}
    selected = set(payload.selected_keys)

    def priority(item):
        key = item["reportKey"]
        return key not in selected, key not in primary

    # Match syndicated copies to the user's choices after preparing the shared sheets.
    images = [min(copies, key=priority) for copies in gallery.copies]
    context = {
        "事件": event["title"],
        "摘要": event["summary"][:1000],
        "标题": payload.title,
        "写作角度": payload.personal_viewpoint,
        "提纲": payload.outline,
        "图集": [
            {"index": i, "信源": item["source"][:80], "图注": item["alt"][:80]}
            for i, item in enumerate(images, 1)
        ],
    }
    model = get_llm_client()
    suggestions = await model.recommend_images(context, gallery.sheets)
    if response is not None:
        response.headers["Server-Timing"] = (
            f"prepare;dur={(ready - start) * 1000:.0f}, vision;dur={(time.monotonic() - ready) * 1000:.0f}"
        )
    used = set()
    for suggestion in suggestions:
        if not isinstance(suggestion, dict):
            continue
        index, reason = suggestion.get("index"), suggestion.get("reason")
        if type(index) is not int or not 1 <= index <= len(images) or index in used:
            continue
        if not isinstance(reason, str) or not reason.strip():
            continue
        used.add(index)
        picks.append({**images[index - 1], "reason": reason.strip()[:80]})
        if len(picks) == 3:
            break
    if suggestions and not picks:
        raise HTTPException(502, "模型返回的图片编号或理由无效，请重试。")
    return result
