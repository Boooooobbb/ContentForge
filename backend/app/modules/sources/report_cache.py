"""Shared, short-lived AIHOT report previews. Never store user selections or generated images."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
from datetime import datetime, timedelta
from io import BytesIO
from typing import Annotated, Any

import httpx
from fastapi import BackgroundTasks, Depends, HTTPException
from PIL import Image, ImageOps
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.database import get_db
from app.core.models import RuntimeKV, utcnow
from app.modules.studio.article_assets import fetch_image
from app.modules.studio.report_images import read_preview

log = logging.getLogger(__name__)
_BRIEF = "aihot:brief:"
_THUMB = "aihot:thumb:"
_TTL = timedelta(days=1)


def _sync_session(tasks: BackgroundTasks, db: Annotated[Session, Depends(get_db)]) -> Session:
    db.info["ranking_tasks"] = tasks
    return db


SyncSession = Annotated[Session, Depends(_sync_session)]


def _fetch(db: Session, prefix: str, keys: list[str]) -> dict[str, dict[str, Any]]:
    if not keys:
        return {}
    rows = db.execute(select(RuntimeKV.key, RuntimeKV.value).where(
        RuntimeKV.key.in_([prefix + key for key in keys]),
        RuntimeKV.updated_at > utcnow() - _TTL,
    ))
    return {key[len(prefix):]: value for key, value in rows}


def briefs(db: Session, keys: list[str]) -> dict[str, dict[str, Any]]:
    return _fetch(db, _BRIEF, keys)


def digest(url: str) -> str:
    return hashlib.sha256(url.encode()).hexdigest()


def thumbnails(db: Session, keys: list[str]) -> dict[str, str]:
    return {k: v["webp"] for k, v in _fetch(db, _THUMB, keys).items()}


def _available(db: Session, keys: set[str], max_age: timedelta) -> set[str]:
    if not keys:
        return set()
    rows = db.scalars(select(RuntimeKV.key).where(
        RuntimeKV.key.in_([_THUMB + key for key in keys]),
        RuntimeKV.updated_at > utcnow() - max_age,
    ))
    return {key[len(_THUMB):] for key in rows}


def display_briefs(db: Session, keys: list[str]) -> dict[str, dict[str, Any]]:
    """Inline the first screen only. Other thumbnails load lazily from the authenticated API."""
    details = briefs(db, keys)
    images = [img for key in keys if key in details for img in details[key]["images"]]
    hashes = [digest(img["url"]) for img in images]
    inline = thumbnails(db, hashes[:6])
    available = _available(db, set(hashes[6:]), _TTL)
    budget = 256_000
    for img, key in zip(images, hashes, strict=True):
        if key in inline and len(inline[key]) <= budget:
            img["thumbnail"] = "data:image/webp;base64," + inline[key]
            budget -= len(inline[key])
        elif key in inline or key in available:
            img["thumbnail"] = f"/api/v1/sources/previews/{key}"
    return details


def _store(bind: Engine, key: str, value: dict, started: datetime) -> None:
    insert = sqlite_insert if bind.dialect.name == "sqlite" else pg_insert
    stmt = insert(RuntimeKV).values(key=key, value=value, updated_at=started)
    with Session(bind) as db, db.begin():
        db.execute(stmt.on_conflict_do_update(
            index_elements=[RuntimeKV.key],
            set_={"value": stmt.excluded.value, "updated_at": stmt.excluded.updated_at},
            where=RuntimeKV.updated_at < stmt.excluded.updated_at,
        ))


def _compress(data: bytes) -> str | None:
    try:
        with Image.open(BytesIO(data), formats=["JPEG", "PNG", "WEBP", "GIF", "AVIF"]) as image:
            if min(image.size) < 80 or image.width * image.height > 16_000_000:
                return None
            image.thumbnail((480, 360))
            out = BytesIO()
            ImageOps.exif_transpose(image).save(out, "WEBP", quality=78, method=2)
            return base64.b64encode(out.getvalue()).decode("ascii")
    except (OSError, ValueError, SyntaxError, Image.DecompressionBombError, KeyError):
        return None


async def warm_ranked(bind: Engine, material_ids: list[int]) -> None:
    """Run after the rank transaction commits, with no request-scoped connection or model calls."""
    from app.modules.sources import stories

    reports, downloads, decoders = asyncio.Semaphore(10), asyncio.Semaphore(10), asyncio.Semaphore(2)
    writes = asyncio.Semaphore(2)
    seen: set[str] = set()
    scheduled: set[str] = set()

    async def save(key, value, started):
        async with writes:
            await run_in_threadpool(_store, bind, key, value, started)

    async def retry(load):
        try:
            return await load()
        except HTTPException as exc:
            if exc.status_code != 502:
                raise
            await asyncio.sleep(0.5)
            return await load()

    async def thumbnail(img: dict) -> None:
        try:
            started = utcnow()
            async with downloads:
                data = await read_preview(client, img["thumbnail"], 5_000_000)
                async with decoders:
                    webp = await run_in_threadpool(_compress, data) if data else None
                if not webp:
                    # Same validated, size-limited HTTPS fetch used by article archival.
                    original = await fetch_image(img["url"])
                    if original:
                        async with decoders:
                            webp = await run_in_threadpool(_compress, original[1])
            if not webp:
                return
            await save(_THUMB + digest(img["url"]), {"webp": webp}, started)
        except Exception:
            log.warning("AIHOT thumbnail prefetch failed", exc_info=True)

    async def warm_report(key: str) -> None:
        try:
            async with reports:
                started = utcnow()
                detail = await retry(lambda: stories.brief(key))
            # The signed proxy URLs remain intact for original-resolution drafting and archival.
            await save(_BRIEF + key, detail, started)
            images = {digest(img["url"]): img for img in detail["images"]}
            todo = set(images) - scheduled
            if not todo:
                return
            scheduled.update(todo)
            with Session(bind) as db:
                recent = _available(db, todo, timedelta(hours=2))
            for image_key in todo - recent:
                group.create_task(thumbnail(images[image_key]))
        except Exception:
            log.warning("AIHOT report prefetch failed for %s", key, exc_info=True)

    async def warm_event(mid: int) -> None:
        try:
            with Session(bind) as db:
                event = await retry(lambda: stories.story(db, mid, refresh=True, cache_response=True))
            for row in event["reports"]:
                if row["key"] not in seen:
                    seen.add(row["key"])
                    group.create_task(warm_report(row["key"]))
        except Exception:
            log.warning("AIHOT timeline prefetch failed for %s", mid, exc_info=True)

    try:
        async with (
            asyncio.timeout(90),
            httpx.AsyncClient(timeout=6, follow_redirects=False) as client,
            asyncio.TaskGroup() as group,
        ):
            for mid in material_ids:
                group.create_task(warm_event(mid))
    except TimeoutError:
        log.info("AIHOT preview warmup reached its deadline; missing reports load on demand")
