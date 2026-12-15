"""AIHOT event timeline and individually attributable reporting briefs."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.models import BEIJING, HotRank, Material, RuntimeKV, pool_start, utcnow
from app.modules.sources.service import (
    compute_title_fingerprint,
    compute_url_hash,
    serialize_material,
)
from app.modules.sources.web_extractor import _safe_http_get, validate_outbound_url

_BASE = "https://aihot.news"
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
            accept="text/markdown,text/html,*/*",
            user_agent="aihot-skill/2.0.0 (+https://aihot.news/aihot-skill/)",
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


async def story(db: Session, material_id: int) -> dict[str, Any]:
    material = db.get(Material, material_id)
    match = _ITEM.fullmatch(material.url) if material else None
    if not match:
        raise HTTPException(404, "这条素材没有 AIHOT 事件详情。")
    rank = db.scalar(select(HotRank).where(HotRank.material_id == material_id))
    saved = db.get(RuntimeKV, f"aihot:stories:{rank.source_id}") if rank else None
    story_id = saved.value.get(str(material_id)) if saved else None
    if not story_id:
        # Before story IDs were recorded, the item page linked to the same event.
        link = _STORY.search(await _read(f"/items/{match[1]}"))
        story_id = link[1] if link else None
    if not story_id or not re.fullmatch(r"[a-f0-9-]{36}", story_id):
        raise HTTPException(404, "暂未找到事件时间线，请先同步 AIHOT 热点榜。")
    body = await _read(f"/api/v1/agent/stories/{story_id}?limit=50")
    return parse_story(body, story_id)


class _ItemParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.summary = ""
        self.original = ""
        self.anchor = ""

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        values = dict(attrs)
        if tag == "meta" and values.get("name") == "description":
            self.summary = (values.get("content") or "").strip()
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


async def brief(key: str) -> dict[str, str]:
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,100}", key):
        raise HTTPException(400, "无效的报道编号")
    parser = _ItemParser()
    parser.feed(await _read(f"/items/{key}"))
    if not parser.summary:
        raise HTTPException(502, "该报道暂无可核验的摘要，请改选其他报道。")
    return {"summary": parser.summary[:3000], "original": parser.original}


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
        raise HTTPException(409, "报道列表已更新，请刷新时间线后重新选择。")
    selected = [available[key] for key in dict.fromkeys(keys)]
    semaphore = asyncio.Semaphore(4)

    async def load(key: str) -> dict[str, str]:
        async with semaphore:
            return await brief(key)

    details = await asyncio.gather(*(load(row["key"]) for row in selected))
    now = utcnow()
    db.scalar(select(Material).where(Material.id == material_id).with_for_update())
    materials = []
    seen = set()
    for row, info in zip(selected, details, strict=True):
        url = info["original"] or row["url"]
        if url in seen:
            continue
        seen.add(url)
        existing = db.scalar(
            select(Material).where(
                Material.url == url,
                Material.source_name == row["source"][:200],
                Material.fetched_at >= pool_start(now),
            )
        )
        if existing and "AIHOT 报道" in existing.tags:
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
    result = [serialize_material(mat) for mat in materials]
    db.commit()
    return result
