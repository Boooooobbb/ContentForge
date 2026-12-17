"""Compare AIHOT report previews in one multimodal request, retaining only verified originals."""

import asyncio
import base64
import hashlib
from io import BytesIO
from itertools import zip_longest
from typing import Any

import httpx
from fastapi import HTTPException
from PIL import Image, ImageDraw, ImageFont, ImageOps
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.llm import get_llm_client
from app.modules.sources import stories
from app.modules.studio.report_images import read_preview
from app.modules.studio.schemas import ImageRecommendationRequest

_WIDTH, _HEIGHT = 320, 232
_PER_SHEET = 12
_MAX_IMAGES = 12 * _PER_SHEET


def _tile(data: bytes) -> Image.Image | None:
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF", "AVIF"]) as image:
            if min(image.size) < 80 or image.width * image.height > 16_000_000:
                return None
            image.thumbnail((_WIDTH - 8, _HEIGHT - 32))
            return ImageOps.exif_transpose(image).convert("RGBA")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, KeyError):
        return None


def _sheets(tiles: list[Image.Image]) -> list[str]:
    font = ImageFont.load_default(size=20)
    result = []
    for start in range(0, len(tiles), _PER_SHEET):
        group = tiles[start : start + _PER_SHEET]
        canvas = Image.new(
            "RGB", (min(3, len(group)) * _WIDTH, ((len(group) + 2) // 3) * _HEIGHT), "white"
        )
        draw = ImageDraw.Draw(canvas)
        for i, tile in enumerate(group):
            x, y = i % 3 * _WIDTH, i // 3 * _HEIGHT
            draw.rectangle((x, y, x + _WIDTH - 2, y + 25), fill="#143536")
            draw.text((x + 8, y + 1), str(start + i + 1), font=font, fill="white")
            pos = x + (_WIDTH - tile.width) // 2, y + (_HEIGHT + 26 - tile.height) // 2
            canvas.paste(tile, pos, tile)
        buf = BytesIO()
        canvas.save(buf, format="JPEG", quality=85)
        result.append("data:image/jpeg;base64," + base64.b64encode(buf.getvalue()).decode())
    return result


async def recommend(
    db: Session, material_id: int, payload: ImageRecommendationRequest
) -> dict[str, Any]:
    event = await stories.story(db, material_id)
    # Prefer an already selected report, then the primary source, for syndicated copies.
    reports = sorted(
        event["reports"], key=lambda r: (r["key"] not in payload.selected_keys, not r["primary"])
    )
    limit = asyncio.Semaphore(6)
    loop = asyncio.get_running_loop()
    deadline = loop.time() + 22

    async def collect(report):
        try:
            async with asyncio.timeout_at(deadline), limit:
                detail = await stories.brief(report["key"])
                return [
                    {**img, "reportKey": report["key"], "source": report["source"]}
                    for img in detail["images"]
                ]
        except (HTTPException, TimeoutError):
            return None

    groups = await asyncio.gather(*(collect(r) for r in reports))
    # Interleave reports so even a very long gallery cannot crowd out other outlets.
    unique = {}
    for row in zip_longest(*(group for group in groups if group)):
        for item in row:
            if item:
                unique.setdefault(item["url"], item)
    candidates = list(unique.values())[:_MAX_IMAGES]
    deadline = loop.time() + 38

    async def preview(item):
        try:
            async with asyncio.timeout_at(deadline), limit:
                data = await read_preview(client, item["thumbnail"], 5_000_000)
                return await run_in_threadpool(_tile, data) if data else None
        except TimeoutError:
            return None

    async with httpx.AsyncClient(timeout=6, follow_redirects=False) as client:
        previews = await asyncio.gather(*(preview(item) for item in candidates))

    images, tiles = [], []
    seen = set()
    for item, tile in zip(candidates, previews, strict=True):
        if tile is None:
            continue
        digest = hashlib.sha256(tile.tobytes()).digest()
        if digest not in seen:
            seen.add(digest)
            images.append(item)
            tiles.append(tile)

    picks = []
    result = {
        "items": picks,
        "report_count": len(reports) - groups.count(None),
        "image_count": len(images),
        "skipped_reports": max(len(reports), event["report_count"])
        - len(reports)
        + groups.count(None),
        "skipped_images": len(unique) - len(candidates) + previews.count(None),
    }
    if not images:
        return result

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
    suggestions = await model.recommend_images(context, await run_in_threadpool(_sheets, tiles))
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
