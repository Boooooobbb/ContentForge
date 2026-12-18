"""AIHOT event timeline and individually attributable reporting briefs."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import re
import time
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import HTTPException
from sqlalchemy import String, cast, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, aliased

from app.core.models import BEIJING, HotRank, Material, ReportImages, RuntimeKV, pool_start, utcnow
from app.modules.sources import report_cache
from app.modules.sources.service import (
    compute_title_fingerprint,
    compute_url_hash,
    serialize_material,
)
from app.modules.sources.web_extractor import _safe_http_get, validate_outbound_url

_BASE = "https://aihot.news"
REPORT_LIMIT = 50
_FRESH_SECONDS = 60
_PREVIEW_SECONDS = 86400
_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_inflight: dict[tuple[asyncio.AbstractEventLoop, str], asyncio.Task] = {}
_clients: dict[asyncio.AbstractEventLoop, httpx.AsyncClient] = {}


@asynccontextmanager
async def report_connections() -> AsyncIterator[None]:
    """Reuse TLS connections for public AIHOT pages within one application lifespan."""
    loop = asyncio.get_running_loop()
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(5, read=12),
        follow_redirects=False,
        limits=httpx.Limits(max_connections=16, max_keepalive_connections=8, keepalive_expiry=30),
    ) as client:
        _clients[loop] = client
        try:
            yield
        finally:
            _clients.pop(loop, None)


async def _cached(
    key: str, ttl: int, load: Callable[[], Awaitable[dict[str, Any]]], refresh: bool = False
) -> dict[str, Any]:
    """Share successful, parsed public AIHOT data. Never cache user selections or errors."""
    hit = _cache.get(key)
    if hit and not refresh and hit[0] > time.monotonic():
        _cache.move_to_end(key)
        return hit[1]
    pending = (asyncio.get_running_loop(), key)

    async def fill() -> dict[str, Any]:
        try:
            value = await load()
            _cache[key] = (time.monotonic() + ttl, value)
            _cache.move_to_end(key)
            if len(_cache) > 128:
                _cache.popitem(last=False)
            return value
        finally:
            _inflight.pop(pending, None)

    if pending not in _inflight:
        _inflight[pending] = asyncio.create_task(fill())
    return await asyncio.shield(_inflight[pending])


_ITEM = re.compile(r"https://aihot\.news/items/([a-zA-Z0-9_-]{1,100})/?")
_STORY = re.compile(r"/story/([a-f0-9-]{36})")
_ROW = re.compile(
    r"^\d+\.\s+(\d{2}-\d{2} \d{2}:\d{2})\s+·\s+(.+?)\s+·\s+"
    r"\[(.+)\]\(https://aihot\.news/items/([\w-]+)\)",
    re.MULTILINE | re.ASCII,
)


async def _read(path: str) -> str:
    try:
        _, _, body, _ = await _safe_http_get(
            _BASE + path,
            accept="text/html" if path.startswith("/items/") else "text/markdown,text/html,*/*",
            user_agent="aihot-skill/2.0.0 (+https://aihot.news/aihot-skill/)",
            shared_client=_clients.get(asyncio.get_running_loop()),
        )
        return body
    except (httpx.HTTPError, ValueError, OSError) as exc:
        raise HTTPException(502, "暂时无法读取 AIHOT，请稍后重试。") from exc


def parse_story(body: str, story_id: str) -> dict[str, Any]:
    body = body.replace("\r", "").split("［AIHOT 不可信外部资料结束］")[0]
    intro, _, timeline = body.partition("报道时间线")
    stats = re.search(r"(\d+) 篇报道\s*·\s*(\d+) 个信源", intro)
    rows = []
    seen = set()
    for date, source, title, key in _ROW.findall(timeline):
        if key in seen:
            continue
        seen.add(key)
        rows.append(
            {
                "key": key,
                "time": date,
                "source": source.removesuffix("（一手）"),
                "primary": source.endswith("（一手）"),
                "title": title,
                "url": f"{_BASE}/items/{key}",
            }
        )
    if not rows or not stats:
        raise HTTPException(502, "事件时间线暂不可用，请稍后重试。")
    return {
        "title": intro.splitlines()[0].split("：", 1)[-1].strip(),
        "url": f"{_BASE}/story/{story_id}",
        "summary": intro.partition("事件综述：")[2].strip(),
        "report_count": int(stats[1]),
        "source_count": int(stats[2]),
        "reports": rows,
    }


def _source(db: Session, material_id: int):
    ranking = aliased(RuntimeKV)
    row = db.execute(
        select(Material.url, ranking.value.label("ids"), RuntimeKV.value.label("snapshot"))
        .select_from(Material)
        .outerjoin(HotRank, HotRank.material_id == Material.id)
        .outerjoin(ranking, ranking.key == "aihot:stories:" + cast(HotRank.source_id, String))
        .outerjoin(RuntimeKV, RuntimeKV.key == f"aihot:timeline:{material_id}")
        .where(Material.id == material_id)
    ).first()
    match = _ITEM.fullmatch(row.url) if row else None
    if not match:
        return None
    story_id = (row.ids or {}).get(str(material_id))
    saved = row.snapshot or {}
    if saved.get("item") != match[1] or (story_id and saved.get("story_id") != story_id):
        saved = {}
    return match[1], story_id, saved


def timeline_preview(db: Session, materials: list[Material]) -> dict[str, Any] | None:
    """Include the last good timeline in the editor's initial response, without network I/O."""
    mid = next((m.id for m in materials if _ITEM.fullmatch(m.url)), None)
    source = _source(db, mid) if mid else None
    if not source:
        return None
    _, _, saved = source
    age = max(0, time.time() - saved.get("checked", 0))
    if not saved or age >= _PREVIEW_SECONDS:
        return None
    # Match the editor's default view: first report from each distinct source.
    by_source = {}
    for row in saved["event"]["reports"]:
        by_source.setdefault(row["source"], row["key"])
    details = report_cache.display_briefs(db, list(by_source.values())[:4])
    return {
        "material_id": mid, "story": saved["event"],
        "fresh_ms": max(0, int((_FRESH_SECONDS - age) * 1000)),
        **({"briefs": details} if details else {}),
    }


def _save_timeline(db: Session, mid: int, item: str, result: dict[str, Any]) -> None:
    # Only public timeline metadata is shared, never selections, article text or API settings.
    value = {**result, "item": item, "story_id": result["event"]["url"].rsplit("/", 1)[-1]}
    now = utcnow()
    insert = sqlite_insert if db.get_bind().dialect.name == "sqlite" else pg_insert
    stmt = insert(RuntimeKV).values(key=f"aihot:timeline:{mid}", value=value, updated_at=now)
    try:
        db.execute(stmt.on_conflict_do_update(
            index_elements=[RuntimeKV.key], set_={"value": value, "updated_at": now},
            where=RuntimeKV.value["checked"].as_float() < result["checked"],
        ))
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logging.getLogger(__name__).warning("Could not cache AIHOT timeline for %s", mid)


async def story(
    db: Session, material_id: int, *, refresh: bool = False, cache_response: bool = False
) -> dict[str, Any]:
    source = _source(db, material_id)
    if not source:
        raise HTTPException(404, "这条素材没有 AIHOT 事件详情。")
    item, story_id, saved = source
    if cache_response:
        # The timeline endpoint is read-only. Release the connection before waiting for AIHOT.
        db.rollback()
    if not refresh and saved and time.time() - saved["checked"] < _FRESH_SECONDS:
        return saved["event"]

    async def fetch():
        # A former ranked item no longer has a HotRank row. Reuse its verified event ID.
        known_id = story_id or (saved.get("story_id") if not refresh else None)
        event = await _load_story(item, known_id)
        return {"event": event, "checked": time.time()}

    result = await _cached(
        f"story:{story_id or item}", _FRESH_SECONDS, fetch, refresh
    )
    if cache_response and result["checked"] > saved.get("checked", 0):
        _save_timeline(db, material_id, item, result)
    return result["event"]


async def _load_story(item_key: str, story_id: str | None) -> dict[str, Any]:
    if not story_id:
        # Before story IDs were recorded, the item page linked to the same event.
        link = _STORY.search(await _read(f"/items/{item_key}"))
        story_id = link[1] if link else None
    if not story_id or not re.fullmatch(r"[a-f0-9-]{36}", story_id):
        raise HTTPException(404, "暂未找到事件时间线，请先同步 AIHOT 热点榜。")
    body = await _read(f"/api/v1/agent/stories/{story_id}?limit={REPORT_LIMIT}")
    return parse_story(body, story_id)


def _original_image(attrs: dict[str, str | None]) -> str | None:
    # AIHOT's display URL expires. Only retain the media URL from its article image tags.
    src = attrs.get("src") or ""
    if not src.startswith(("/api/img-proxy?", f"{_BASE}/api/img-proxy?")):
        return None
    for dimension in ("width", "height"):
        size = attrs.get(dimension) or ""
        if re.fullmatch(r"\d{1,4}", size) and int(size) < 80:
            return None
    try:
        params = parse_qs(urlsplit(src).query, max_num_fields=16)
        url = params["u"][0]
        if len(url) > 2048 or re.search(r'[\s<>"\\\x00-\x1f\x7f]', url):
            return None
        parts = urlsplit(url)
        if (
            parts.scheme != "https" or parts.username is not None or parts.port not in (None, 443)
            or not validate_outbound_url(url)[0]
            or parts.path.lower().endswith((".svg", ".ico"))
        ):
            return None
        return url.replace("(", "%28").replace(")", "%29")
    except (KeyError, ValueError):
        return None


class _ItemParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.summary = ""
        self.original = ""
        self.anchor = ""
        self.images: dict[str, tuple[str, str]] = {}

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "img":
            url = _original_image(values)
            if url:
                src = values["src"] or ""
                thumbnail = _BASE + src if src.startswith("/") else src
                self.images.setdefault(url, ((values.get("alt") or "").strip()[:180], thumbnail))
        if tag == "meta":
            name = values.get("name") or values.get("property")
            if name == "description" or (not self.summary and name in {"og:description", "twitter:description"}):
                self.summary = (values.get("content") or "").strip() or self.summary
        if tag == "a":
            self.anchor = values.get("href") or ""

    def handle_data(self, data: str) -> None:
        if (
            self.anchor and data.strip() in {"打开原文", "原文"} and not self.original
            and len(self.anchor) <= 1000 and validate_outbound_url(self.anchor)[0]
        ):
            self.original = self.anchor

    def handle_endtag(self, tag: str) -> None:
        if tag == "a":
            self.anchor = ""


async def brief(key: str) -> dict[str, Any]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", key):
        raise HTTPException(400, "无效的报道编号")
    return await _cached("report:" + key, 300, lambda: _load_brief(key))


async def _load_brief(key: str) -> dict[str, Any]:
    parser = _ItemParser()
    parser.feed(await _read(f"/items/{key}"))
    if not parser.summary:
        raise HTTPException(502, "该报道暂无可核验的摘要，请改选其他报道。")
    images = [
        {
            "id": hashlib.sha256(f"{key}:{url}".encode()).hexdigest(),
            "url": url, "alt": alt, "thumbnail": thumbnail,
        }
        for url, (alt, thumbnail) in parser.images.items()
    ]
    return {"summary": parser.summary[:3000], "original": parser.original, "images": images}


def _published(value: str, now: datetime) -> datetime:
    local = now.astimezone(BEIJING)
    year = local.year - int(int(value[:2]) > local.month)
    return (
        datetime.strptime(f"{year}-{value}", "%Y-%m-%d %H:%M")
        .replace(tzinfo=BEIJING)
        .astimezone(UTC)
    )


async def select_reports(db: Session, material_id: int, keys: list[str]) -> list[dict[str, Any]]:
    event = await story(db, material_id)
    available = {row["key"]: row for row in event["reports"]}
    if any(key not in available for key in keys):
        # A newer timeline can arrive from another instance of the app.
        event = await story(db, material_id, refresh=True)
        available = {row["key"]: row for row in event["reports"]}
        if any(key not in available for key in keys):
            raise HTTPException(409, "报道列表已更新，请刷新时间线后重新选择。")
    selected = [available[key] for key in dict.fromkeys(keys)]
    cached = report_cache.briefs(db, list(dict.fromkeys(keys)))
    semaphore = asyncio.Semaphore(6)

    async def load(key: str) -> dict[str, Any]:
        async with semaphore:
            try:
                return cached.get(key) or await brief(key)
            except HTTPException as exc:
                source = available[key]["source"]
                raise HTTPException(
                    exc.status_code, f"无法读取「{source}」的报道，请重试或取消勾选该报道。"
                ) from exc

    details = await asyncio.gather(*(load(row["key"]) for row in selected))
    now = utcnow()
    db.scalar(select(Material.id).where(Material.id == material_id).with_for_update())
    urls = [info["original"] or row["url"] for row, info in zip(selected, details, strict=True)]
    existing_reports = {
        (m.url, m.source_name): m
        for m in db.scalars(
            select(Material).where(Material.url.in_(urls), Material.fetched_at >= pool_start(now))
        )
        if "AIHOT 报道" in m.tags
    }
    materials = []
    image_sets: dict[str, dict[str, dict[str, str]]] = {}
    for row, info, url in zip(selected, details, urls, strict=True):
        links = {
            img["id"]: {"url": img["url"], "alt": img["alt"], "thumbnail": img["thumbnail"]}
            for img in info["images"]
        }
        if url in image_sets:
            image_sets[url].update(links)
            continue
        image_sets[url] = links
        existing = existing_reports.get((url, row["source"][:200]))
        if existing:
            materials.append(existing)
            continue
        title = row["title"][:500]
        kind = "一手发布" if row["primary"] else "媒体报道"
        content = f"{row['time']}（北京时间） · {row['source']} · {kind}。AIHOT 报道摘要：{info['summary']}"
        mat = Material(
            title=title,
            url=url,
            summary=info["summary"],
            content=content,
            source_name=row["source"][:200],
            tags=["AIHOT 报道", kind],
            published_at=_published(row["time"], now),
            fetched_at=now,
            url_hash=compute_url_hash(url),
            title_fingerprint=compute_title_fingerprint(title),
        )
        db.add(mat)
        materials.append(mat)
    db.flush()
    saved_images = {
        record.material_id: record for record in db.scalars(
            select(ReportImages).where(ReportImages.material_id.in_([mat.id for mat in materials]))
        )
    }
    for mat in materials:
        images = image_sets[mat.url]
        saved = saved_images.get(mat.id)
        if saved:
            saved.images = images
            saved.report_url = mat.url
        elif images:
            db.add(ReportImages(material_id=mat.id, report_url=mat.url, images=images))
    result = [serialize_material(mat) for mat in materials]
    db.commit()
    return result
