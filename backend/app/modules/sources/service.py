"""Business logic for Module 1: Sources (信息源管理与素材采集去重)."""

from __future__ import annotations

import asyncio
import difflib
import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

import httpx
from fastapi import BackgroundTasks, HTTPException
from sqlalchemy import delete, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.material_retention import MARKER, feed_key
from app.core.models import (
    HotRank,
    Material,
    RuntimeKV,
    Source,
    Template,
    TopicBriefing,
    TopicMaterialLink,
    pool_start,
    today_str,
)
from app.core.responses import SourceType
from app.core.seed import AIHOT_HOT_URL, AIHOT_SOURCE_URL
from app.modules.sources import aihot, report_cache, state_store
from app.modules.sources.scheduler import compute_source_schedule, sources_scheduler
from app.modules.sources.schemas import (
    ManualMaterialCreate,
    MaterialUpdate,
    OpmlImportRequest,
    SourceCreate,
    SourceUpdate,
)
from app.modules.sources.web_extractor import (
    _safe_http_get,
    extract_webpage,
    parse_feed_document,
    parse_xml_resilient,
    test_rss_feed,
    validate_outbound_url,
)

logger = logging.getLogger(__name__)

TITLE_SIMILARITY_THRESHOLD = 0.85
RECENT_DEDUP_WINDOW = 250
DEDUP_DETAILS_LIMIT = 20
CONCURRENT_FETCH_LIMIT = 5

TRACKING_QUERY_KEYS = frozenset(
    {
        "spm",
        "from",
        "ref",
        "fbclid",
        "gclid",
        "igshid",
        "chksm",
        "scene",
        "mpshare",
        "srcid",
    }
)

ALLOWED_SORT_BY = frozenset({"id", "weight", "last_fetched_at"})

_TITLE_LEADING_PREFIX_RE = re.compile(
    r"^(?:"
    r"【[^】]{1,30}】"
    r"|\[[^\]]{1,30}\]"
    r"|（[^）]{1,30}）"
    r"|\([^)]{1,30}\)"
    r"|(?:快讯|重磅|突发|深度|独家|早报|晚报|精选|Breaking)\s*[:：]"
    r")\s*",
    re.IGNORECASE,
)


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _as_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _normalize_url(url: str) -> str:
    """Canonicalize URL: strip tracking params & fragment, sort query, lowercase host."""
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme and parsed.netloc:
        scheme = parsed.scheme.lower()
        netloc = parsed.netloc.lower()
        path = parsed.path.rstrip("/")
        filtered_params = [
            (key, value)
            for key, value in parse_qsl(parsed.query, keep_blank_values=False)
            if not key.lower().startswith("utm_") and key.lower() not in TRACKING_QUERY_KEYS
        ]
        filtered_params.sort(key=lambda pair: (pair[0], pair[1]))
        query = urlencode(filtered_params, doseq=True)
        return f"{scheme}://{netloc}{path}" + (f"?{query}" if query else "")
    without_fragment = cleaned.split("#", 1)[0]
    return without_fragment.rstrip("/")


def compute_url_hash(url: str) -> str:
    normalized = _normalize_url(url)
    if not normalized:
        return ""
    return hashlib.sha256(normalized.encode()).hexdigest()


def strip_title_prefix(title: str) -> str:
    """Strip common Chinese/English media prefixes (【机器之心】, 快讯：, Breaking:)."""
    current = (title or "").strip()
    while current:
        stripped = _TITLE_LEADING_PREFIX_RE.sub("", current, count=1).strip()
        if not stripped or stripped == current:
            break
        current = stripped
    return current


def normalize_title(title: str) -> str:
    cleaned = strip_title_prefix(title)
    return re.sub(r"[\W_]+", "", cleaned.lower())


def compute_title_fingerprint(title: str) -> str:
    norm = normalize_title(title)
    return hashlib.sha256(norm.encode()).hexdigest()[:32]


def compute_title_similarity(norm_a: str, norm_b: str) -> float:
    """Hybrid similarity combining SequenceMatcher and char 2-gram Jaccard for Chinese titles."""
    if not norm_a or not norm_b:
        return 0.0
    if norm_a == norm_b:
        return 1.0

    seq_ratio = difflib.SequenceMatcher(None, norm_a, norm_b).ratio()
    if min(len(norm_a), len(norm_b)) >= 8:
        bigrams_a = {norm_a[i : i + 2] for i in range(len(norm_a) - 1)}
        bigrams_b = {norm_b[i : i + 2] for i in range(len(norm_b) - 1)}
        union = bigrams_a | bigrams_b
        bigram_jaccard = (len(bigrams_a & bigrams_b) / len(union)) if union else 0.0
        return max(seq_ratio, bigram_jaccard)
    return seq_ratio


def _parse_feed_xml(xml_text: str) -> list[dict[str, Any]]:
    """Parse RSS 2.0 or Atom XML using Python stdlib xml.etree.ElementTree."""
    return parse_feed_document(xml_text)["items"]




def serialize_source(
    source: Source,
    *,
    material_count: int = 0,
    health: dict[str, Any] | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    next_fetch_at, is_due = compute_source_schedule(source, now=now)
    return {
        "id": source.id,
        "name": source.name,
        "source_type": source.source_type,
        "url": source.url,
        "fetch_interval_minutes": source.fetch_interval_minutes,
        "tags": list(source.tags or []),
        "ip_topic": source.ip_topic,
        "weight": source.weight,
        "is_active": source.is_active,
        "last_fetched_at": source.last_fetched_at.isoformat() if source.last_fetched_at else None,
        "material_count": int(material_count),
        "next_fetch_at": next_fetch_at,
        "is_due": is_due,
        "health": state_store.format_public_health(health),
        "created_at": source.created_at.isoformat() if source.created_at else None,
        "updated_at": source.updated_at.isoformat() if source.updated_at else None,
    }


def serialize_material(
    material: Material,
    *,
    include_content: bool = True,
    content_length: int | None = None,
) -> dict[str, Any]:
    raw_content = material.content if include_content else ""
    measured_len = (
        int(content_length) if content_length is not None else len(material.content or "")
    )
    return {
        "id": material.id,
        "source_id": material.source_id,
        "title": material.title,
        "url": material.url,
        "summary": material.summary,
        "content": raw_content,
        "content_length": measured_len,
        "source_name": material.source_name,
        "tags": list(material.tags or []),
        "published_at": material.published_at.isoformat() if material.published_at else None,
        "fetched_at": material.fetched_at.isoformat() if material.fetched_at else None,
        "is_manual": material.is_manual,
    }


def serialize_material_row(row: Any) -> dict[str, Any]:
    return {
        "id": int(row.id),
        "source_id": row.source_id,
        "title": row.title,
        "url": row.url,
        "summary": row.summary,
        "content": "",
        "content_length": int(row.content_length or 0),
        "source_name": row.source_name,
        "tags": list(row.tags or []),
        "published_at": row.published_at.isoformat() if row.published_at else None,
        "fetched_at": row.fetched_at.isoformat() if row.fetched_at else None,
        "is_manual": bool(row.is_manual),
    }


def _rankings(db: Session) -> dict[int, HotRank]:
    return {rank.material_id: rank for rank in db.scalars(
        select(HotRank).where(HotRank.synced_at >= pool_start())
    )}


def _with_rank(item: dict[str, Any], ranks: dict[int, HotRank]) -> dict[str, Any]:
    rank = ranks.get(item["id"])
    if rank:
        item["aihot"] = {"rank": rank.rank, "source_count": rank.source_count,
                         "latest": rank.latest, "synced_at": rank.synced_at.isoformat()}
    return item


def get_material(db: Session, material_id: int) -> dict[str, Any]:
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail=f"原始素材 #{material_id} 不存在")
    return _with_rank(serialize_material(material, include_content=True), _rankings(db))


def _get_source_material_counts(db: Session) -> dict[int, int]:
    """Batch-aggregate material counts per source_id in a single SQL query (zero N+1)."""
    rows = db.execute(
        select(Material.source_id, func.count(Material.id))
        .where(Material.source_id.is_not(None), Material.fetched_at >= pool_start())
        .group_by(Material.source_id)
    ).all()
    return {int(src_id): int(cnt) for src_id, cnt in rows if src_id is not None}


def _get_single_source_material_count(db: Session, source_id: int) -> int:
    src = db.get(Source, source_id)
    if src and src.url == AIHOT_HOT_URL:
        return int(db.scalar(select(func.count()).select_from(HotRank).where(
            HotRank.source_id == source_id, HotRank.synced_at >= pool_start()
        )) or 0)
    count = db.scalar(select(func.count(Material.id)).where(Material.source_id == source_id, Material.fetched_at >= pool_start()))
    return int(count or 0)


def _find_duplicate_match(
    db: Session,
    title: str,
    url: str,
    recent_materials: list[Material],
    seen_url_map: dict[str, tuple[Material | None, str]],
    seen_batch_titles: list[tuple[str, Material | None, str]],
) -> tuple[Material | None, str | None, float | None, str | None]:
    """Check URL SHA-256 dedup and hybrid Chinese title similarity (>= 0.85) dedup."""
    url_hash = compute_url_hash(url)
    norm_title = normalize_title(title)
    title_fp = compute_title_fingerprint(title)

    if url_hash:
        if url_hash in seen_url_map:
            matched_mat, matched_title = seen_url_map[url_hash]
            return matched_mat, "url", None, matched_title

        for existing in recent_materials:
            if existing.url_hash == url_hash or (
                existing.url and compute_url_hash(existing.url) == url_hash
            ):
                return existing, "url", None, existing.title

        clean_url = (url or "").strip()
        existing_by_url = db.scalar(
            select(Material).where(Material.fetched_at >= pool_start(), or_(Material.url_hash == url_hash, Material.url == clean_url))
        )
        if existing_by_url is not None:
            return existing_by_url, "url", None, existing_by_url.title

    if norm_title:
        for existing in recent_materials:
            if existing.title_fingerprint and existing.title_fingerprint == title_fp:
                return existing, "title_similarity", 1.0, existing.title
            existing_norm = normalize_title(existing.title)
            if not existing_norm:
                continue
            ratio = compute_title_similarity(norm_title, existing_norm)
            if ratio >= TITLE_SIMILARITY_THRESHOLD:
                return existing, "title_similarity", round(ratio, 3), existing.title

        for batch_norm, batch_mat, batch_title in seen_batch_titles:
            ratio = compute_title_similarity(norm_title, batch_norm)
            if ratio >= TITLE_SIMILARITY_THRESHOLD:
                return batch_mat, "title_similarity", round(ratio, 3), batch_title

    return None, None, None, None


def list_sources(
    db: Session,
    *,
    source_type: str | None = None,
    is_active: bool | None = None,
    q: str | None = None,
    sort_by: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(Source)

    if source_type and source_type.strip() and source_type.strip().lower() != "all":
        st_val = source_type.strip().lower()
        if st_val not in {item.value for item in SourceType}:
            raise HTTPException(status_code=400, detail=f"无效的订阅源类型: {st_val}")
        stmt = stmt.where(Source.source_type == st_val)

    if is_active is not None:
        stmt = stmt.where(Source.is_active.is_(is_active))

    sort_key = (sort_by or "id").strip().lower()
    if sort_key not in ALLOWED_SORT_BY:
        raise HTTPException(status_code=400, detail=f"无效的排序字段: {sort_key}")

    rows = list(db.scalars(stmt.order_by(Source.id.desc())).all())

    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            row
            for row in rows
            if needle in (row.name or "").lower()
            or needle in (row.ip_topic or "").lower()
            or needle in (row.url or "").lower()
            or any(needle in str(tag).lower() for tag in (row.tags or []))
        ]

    if sort_key == "weight":
        rows.sort(key=lambda r: (r.weight, r.id), reverse=True)
    elif sort_key == "last_fetched_at":
        min_dt = datetime.min.replace(tzinfo=UTC)
        rows.sort(
            key=lambda r: (
                r.last_fetched_at is not None,
                _as_utc(r.last_fetched_at) or min_dt,
                r.id,
            ),
            reverse=True,
        )

    counts_map = _get_source_material_counts(db)
    for src in rows:
        if src.url == AIHOT_HOT_URL:
            counts_map[src.id] = _get_single_source_material_count(db, src.id)
    health_map = state_store.get_all_source_health(db=db)
    now = _utcnow()
    return [
        serialize_source(
            row,
            material_count=counts_map.get(row.id, 0),
            health=health_map.get(str(row.id)),
            now=now,
        )
        for row in rows
    ]


def create_source(db: Session, payload: SourceCreate) -> dict[str, Any]:
    now = _utcnow()
    source = Source(
        name=payload.name,
        source_type=payload.source_type.value,
        url=payload.url,
        fetch_interval_minutes=payload.fetch_interval_minutes,
        tags=payload.tags,
        ip_topic=payload.ip_topic,
        weight=payload.weight,
        is_active=payload.is_active,
        last_fetched_at=None,
        created_at=now,
        updated_at=now,
    )
    db.add(source)
    db.commit()
    db.refresh(source)
    return serialize_source(source, material_count=0, health=None, now=now)


def update_source(db: Session, source_id: int, payload: SourceUpdate) -> dict[str, Any]:
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"订阅源 #{source_id} 不存在")

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if field == "source_type" and value is not None:
            setattr(source, field, value.value if hasattr(value, "value") else str(value))
        else:
            setattr(source, field, value)

    if source.url != AIHOT_HOT_URL:
        db.execute(delete(HotRank).where(HotRank.source_id == source.id))
    source.updated_at = _utcnow()
    db.commit()
    db.refresh(source)
    mat_count = _get_single_source_material_count(db, source.id)
    health = state_store.get_source_health(source.id, db=db)
    return serialize_source(source, material_count=mat_count, health=health)


def delete_source(db: Session, source_id: int) -> dict[str, Any]:
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"订阅源 #{source_id} 不存在")
    db.delete(source)
    db.commit()
    state_store.remove_source_health(source_id)
    return {"deleted": True, "id": source_id}


def toggle_source(db: Session, source_id: int) -> dict[str, Any]:
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"订阅源 #{source_id} 不存在")
    source.is_active = not source.is_active
    source.updated_at = _utcnow()
    db.commit()
    db.refresh(source)
    mat_count = _get_single_source_material_count(db, source.id)
    health = state_store.get_source_health(source.id, db=db)
    return serialize_source(source, material_count=mat_count, health=health)


async def _fetch_feed_items(
    source: Source,
    *,
    etag: str | None = None,
    last_modified: str | None = None,
) -> tuple[list[dict[str, Any]], str, str | None, dict[str, Any]]:
    """Fetch RSS/Atom items honestly: report fetch failures without synthesizing entries.

    Returns `(items, fetch_mode, error_message, http_meta)`.
    """
    url = (source.url or "").strip()

    if not url:
        return [], "failed", "该订阅源未配置有效的 RSS/Atom 地址，未执行抓取。", {}

    ok_url, reason = validate_outbound_url(url, resolve_dns=False)
    if not ok_url:
        logger.warning("Blocked outbound RSS fetch for source #%s (%s): %s", source.id, url, reason)
        return [], "failed", reason, {}

    try:
        if url == AIHOT_HOT_URL:
            return await aihot.fetch_hot(), "live", None, {}
        _, _, xml_text, http_meta = await _safe_http_get(
            url,
            accept="application/rss+xml,application/atom+xml,application/xml,text/xml;q=0.9,*/*;q=0.5",
            etag=etag,
            last_modified=last_modified,
        )
        if http_meta.get("not_modified"):
            return [], "not_modified", None, http_meta

        parsed = parse_feed_document(xml_text)
        if parsed["items"]:
            return parsed["items"], "live", None, http_meta
        return (
            [],
            "failed",
            "订阅源返回了空的 RSS/Atom 条目列表，未写入任何素材。",
            http_meta,
        )
    except ValueError as exc:
        return [], "failed", str(exc), {}
    except ET.ParseError:
        return (
            [],
            "failed",
            "订阅源返回的 XML 格式无法解析（非标准 RSS/Atom），未写入假数据。",
            {},
        )
    except httpx.HTTPStatusError as exc:
        return (
            [],
            "failed",
            f"订阅源返回 HTTP {exc.response.status_code}，抓取失败（未写入假数据）。",
            {"status_code": int(exc.response.status_code)},
        )
    except httpx.TimeoutException as exc:
        logger.warning("RSS fetch timed out for source #%s (%s): %s", source.id, url, exc)
        return (
            [],
            "failed",
            "实时抓取失败（连接或读取超时），未写入假数据。",
            {},
        )
    except httpx.ConnectError as exc:
        logger.warning("RSS fetch connect error for source #%s (%s): %s", source.id, url, exc)
        return (
            [],
            "failed",
            "实时抓取失败（网络连接失败），未写入假数据。",
            {},
        )
    except Exception as exc:  # noqa: BLE001
        detail = str(exc).strip() or type(exc).__name__
        logger.warning("RSS fetch failed for source #%s (%s): %s", source.id, url, detail)
        return (
            [],
            "failed",
            f"实时抓取失败（{detail}），未写入假数据。",
            {},
        )


def _ingest_source_fetch_result(
    db: Session,
    source: Source,
    *,
    raw_items: list[dict[str, Any]],
    fetch_mode: str,
    error_message: str | None,
    http_meta: dict[str, Any],
    duration_ms: int,
    scope: str,
) -> dict[str, Any]:
    """Deduplicate and persist fetched items for one source, updating health & fetch history."""
    now = _utcnow()
    inserted_materials: list[Material] = []
    url_dedup_count = 0
    title_dedup_count = 0
    dedup_details: list[dict[str, Any]] = []

    ranking = source.url == AIHOT_HOT_URL
    ranked: list[tuple[Material, dict[str, Any]]] = []
    if raw_items:
        if source.url in (AIHOT_HOT_URL, AIHOT_SOURCE_URL):
            # Serialize concurrent AIHOT writes after the network requests have finished.
            db.execute(select(Source.id).where(Source.url.in_([AIHOT_HOT_URL, AIHOT_SOURCE_URL]))
                       .order_by(Source.id).with_for_update())
        start = pool_start(now)
        marker = db.get(RuntimeKV, MARKER)
        recent_keys = set(marker.value.get("recent", [])) if marker else set()
        current_items = []
        for item in raw_items:
            published = _as_utc(item.get("published_at"))
            if published is not None:
                if not start <= published < start + timedelta(days=1):
                    continue
            elif not ranking and feed_key(item.get("url") or "", item.get("title") or "") in recent_keys:
                continue
            current_items.append(item)
        raw_items = current_items
        recent_materials = list(
            db.scalars(
                select(Material)
                .where(Material.fetched_at >= start)
                .order_by(Material.fetched_at.desc(), Material.id.desc())
                .limit(RECENT_DEDUP_WINDOW)
            ).all()
        )

        seen_url_map: dict[str, tuple[Material | None, str]] = {}
        for mat in recent_materials:
            if mat.url_hash:
                seen_url_map.setdefault(mat.url_hash, (mat, mat.title))
            if mat.url:
                canonical_hash = compute_url_hash(mat.url)
                if canonical_hash:
                    seen_url_map.setdefault(canonical_hash, (mat, mat.title))

        seen_batch_titles: list[tuple[str, Material | None, str]] = []

        for item in raw_items:
            title = (item.get("title") or "").strip()
            if not title:
                continue
            url = (item.get("url") or "").strip()
            matched_mat, reason, similarity, matched_title = _find_duplicate_match(
                db=db,
                title="" if ranking else title,
                url=url,
                recent_materials=recent_materials,
                seen_url_map=seen_url_map,
                seen_batch_titles=seen_batch_titles,
            )
            if reason is not None:
                if ranking and matched_mat is not None:
                    ranked.append((matched_mat, item))
                if reason == "url":
                    url_dedup_count += 1
                else:
                    title_dedup_count += 1
                if len(dedup_details) < DEDUP_DETAILS_LIMIT:
                    dedup_details.append(
                        {
                            "title": title,
                            "url": url,
                            "reason": reason,
                            "similarity": similarity,
                            "matched_title": matched_title
                            or (matched_mat.title if matched_mat else ""),
                        }
                    )
                continue

            url_hash = compute_url_hash(url)
            title_fp = compute_title_fingerprint(title)
            merged_tags = list(dict.fromkeys([*(source.tags or []), *(item.get("tags") or [])]))
            content = (item.get("content") or item.get("summary") or title).strip()
            summary = (item.get("summary") or content[:220]).strip()

            material = Material(
                source_id=source.id,
                title=title,
                url=url,
                summary=summary,
                content=content,
                source_name=source.name,
                tags=merged_tags,
                published_at=item.get("published_at") or now,
                fetched_at=now,
                url_hash=url_hash,
                title_fingerprint=title_fp,
                is_manual=False,
                created_at=now,
            )
            db.add(material)
            inserted_materials.append(material)
            if ranking:
                ranked.append((material, item))
            recent_materials.insert(0, material)
            if url_hash:
                seen_url_map[url_hash] = (material, title)
            seen_batch_titles.append((normalize_title(title), material, title))

    if fetch_mode != "failed":
        warm_ids = []
        if ranked:
            db.flush()
            db.execute(delete(HotRank).where(HotRank.source_id == source.id))
            db.merge(RuntimeKV(key=f"aihot:stories:{source.id}", value={
                str(mat.id): item["story_id"] for mat, item in ranked if item.get("story_id")
            }))
            # A shared RSS material may have a different editorial headline.
            db.merge(RuntimeKV(key=f"aihot:headlines:{source.id}", value={
                str(mat.id): item["title"] for mat, item in ranked
            }))
            for mat, item in ranked:
                if 1 <= item["rank"] <= 4:
                    warm_ids.append(mat.id)
                db.add(HotRank(source_id=source.id, material_id=mat.id, rank=item["rank"],
                               source_count=item["source_count"], latest=item["latest"], synced_at=now))
        source.last_fetched_at = now
        source.updated_at = now
        db.commit()
        if warm_ids and "ranking_tasks" in db.info:
            db.info["ranking_tasks"].add_task(report_cache.warm_ranked, db.get_bind(), warm_ids)
        for mat in inserted_materials:
            db.refresh(mat)
    else:
        db.rollback()

    deduplicated_count = url_dedup_count + title_dedup_count
    state_store.record_source_fetch_result(
        source_id=source.id,
        source_name=source.name,
        scope=scope,
        fetch_mode=fetch_mode,
        fetched_count=len(raw_items),
        inserted_count=len(inserted_materials),
        deduplicated_count=deduplicated_count,
        duration_ms=duration_ms,
        error_message=error_message,
        etag=http_meta.get("etag"),
        last_modified=http_meta.get("last_modified"),
    )

    return {
        "source_id": source.id,
        "fetched_count": len(raw_items),
        "inserted_count": len(inserted_materials),
        "deduplicated_count": deduplicated_count,
        "url_dedup_count": url_dedup_count,
        "title_dedup_count": title_dedup_count,
        "fetch_mode": fetch_mode,
        "not_modified": fetch_mode == "not_modified",
        "duration_ms": duration_ms,
        "error_message": error_message,
        "dedup_details": dedup_details,
        "materials": [serialize_material(m) for m in inserted_materials],
    }


async def fetch_source(
    db: Session,
    source_id: int,
    *,
    scope: str = "single",
) -> dict[str, Any]:
    source = db.get(Source, source_id)
    if source is None:
        raise HTTPException(status_code=404, detail=f"订阅源 #{source_id} 不存在")

    prev_health = state_store.get_source_health(source.id, db=db) or {}
    t0 = time.perf_counter()
    raw_items, fetch_mode, error_message, http_meta = await _fetch_feed_items(
        source,
        etag=prev_health.get("etag"),
        last_modified=prev_health.get("last_modified"),
    )
    duration_ms = max(0, int((time.perf_counter() - t0) * 1000))

    return _ingest_source_fetch_result(
        db,
        source,
        raw_items=raw_items,
        fetch_mode=fetch_mode,
        error_message=error_message,
        http_meta=http_meta,
        duration_ms=duration_ms,
        scope=scope,
    )


async def _timed_fetch_feed(
    source: Source,
    prev_health: dict[str, Any] | None,
) -> tuple[Source, list[dict[str, Any]], str, str | None, dict[str, Any], int]:
    t0 = time.perf_counter()
    health = prev_health or {}
    raw_items, fetch_mode, error_message, http_meta = await _fetch_feed_items(
        source,
        etag=health.get("etag"),
        last_modified=health.get("last_modified"),
    )
    duration_ms = max(0, int((time.perf_counter() - t0) * 1000))
    return source, raw_items, fetch_mode, error_message, http_meta, duration_ms


async def _fetch_raw_feeds_concurrently(
    sources: list[Source],
    health_map: dict[str, dict[str, Any]],
) -> list[tuple[Source, list[dict[str, Any]], str, str | None, dict[str, Any], int]]:
    """Run network fetches concurrently with bounded Semaphore(5) when an event loop is active."""
    if not sources:
        return []

    try:
        asyncio.get_running_loop()
        has_loop = True
    except RuntimeError:
        has_loop = False

    if not has_loop or len(sources) == 1:
        sequential_results = []
        for src in sources:
            sequential_results.append(await _timed_fetch_feed(src, health_map.get(str(src.id))))
        return sequential_results

    semaphore = asyncio.Semaphore(CONCURRENT_FETCH_LIMIT)

    async def _bounded(src: Source):
        async with semaphore:
            return await _timed_fetch_feed(src, health_map.get(str(src.id)))

    return list(await asyncio.gather(*(_bounded(src) for src in sources)))


async def _fetch_source_batch(
    db: Session,
    sources: list[Source],
    *,
    scope: str = "all",
) -> dict[str, Any]:
    batch_t0 = time.perf_counter()
    health_map = state_store.get_all_source_health(db=db)

    # Phase 1: Concurrent network fetches (bounded by Semaphore(5))
    fetched_batch = await _fetch_raw_feeds_concurrently(sources, health_map)

    # Phase 2: Sequential dedup, SQLite writes, and state_store updates
    total_fetched = 0
    total_inserted = 0
    total_dedup = 0
    total_url_dedup = 0
    total_title_dedup = 0
    failed_sources_count = 0
    all_materials: list[dict[str, Any]] = []
    dedup_details: list[dict[str, Any]] = []
    per_source_results: list[dict[str, Any]] = []
    modes: set[str] = set()
    errors: list[str] = []

    for src, raw_items, fetch_mode, error_message, http_meta, duration_ms in fetched_batch:
        res = _ingest_source_fetch_result(
            db,
            src,
            raw_items=raw_items,
            fetch_mode=fetch_mode,
            error_message=error_message,
            http_meta=http_meta,
            duration_ms=duration_ms,
            scope=scope,
        )
        total_fetched += res["fetched_count"]
        total_inserted += res["inserted_count"]
        total_dedup += res["deduplicated_count"]
        total_url_dedup += res["url_dedup_count"]
        total_title_dedup += res["title_dedup_count"]
        modes.add(res["fetch_mode"])
        if res["fetch_mode"] == "failed":
            failed_sources_count += 1
        if res.get("error_message"):
            errors.append(f"{src.name}: {res['error_message']}")
        all_materials.extend(res["materials"])
        remaining_slots = DEDUP_DETAILS_LIMIT - len(dedup_details)
        if remaining_slots > 0 and res["dedup_details"]:
            dedup_details.extend(res["dedup_details"][:remaining_slots])
        per_source_results.append(
            {
                "source_id": src.id,
                "source_name": src.name,
                "fetched_count": res["fetched_count"],
                "inserted_count": res["inserted_count"],
                "deduplicated_count": res["deduplicated_count"],
                "url_dedup_count": res["url_dedup_count"],
                "title_dedup_count": res["title_dedup_count"],
                "fetch_mode": res["fetch_mode"],
                "error_message": res["error_message"],
                "duration_ms": res["duration_ms"],
            }
        )

    if not modes:
        agg_mode = "live"
    elif len(modes) == 1:
        agg_mode = next(iter(modes))
    else:
        agg_mode = "mixed"

    total_duration_ms = max(0, int((time.perf_counter() - batch_t0) * 1000))
    return {
        "sources_processed": len(sources),
        "failed_sources_count": failed_sources_count,
        "fetched_count": total_fetched,
        "inserted_count": total_inserted,
        "deduplicated_count": total_dedup,
        "url_dedup_count": total_url_dedup,
        "title_dedup_count": total_title_dedup,
        "fetch_mode": agg_mode,
        "not_modified": bool(sources) and agg_mode == "not_modified",
        "duration_ms": total_duration_ms,
        "error_message": "；".join(errors[:3]) if errors else None,
        "dedup_details": dedup_details,
        "materials": all_materials,
        "results": per_source_results,
    }


async def fetch_all_active_sources(db: Session) -> dict[str, Any]:
    active_rss_sources = list(
        db.scalars(
            select(Source)
            .where(Source.is_active.is_(True), Source.source_type == "rss")
            .order_by(Source.weight.desc(), Source.id.asc())
        ).all()
    )
    return await _fetch_source_batch(db, active_rss_sources, scope="all")


async def fetch_due_sources(db: Session, *, scope: str = "due") -> dict[str, Any]:
    now = _utcnow()
    active_rss_sources = list(
        db.scalars(
            select(Source)
            .where(Source.is_active.is_(True), Source.source_type == "rss")
            .order_by(Source.weight.desc(), Source.id.asc())
        ).all()
    )
    due_sources = [src for src in active_rss_sources if compute_source_schedule(src, now)[1]]
    batch = await _fetch_source_batch(db, due_sources, scope=scope)
    result = {
        "due_count": len(due_sources),
        **batch,
    }
    if due_sources:
        sources_scheduler.record_run(result)
    return result


async def _scheduled_fetch_due_runner(db: Session) -> dict[str, Any]:
    tasks = BackgroundTasks()
    db.info["ranking_tasks"] = tasks
    result = await fetch_due_sources(db, scope="scheduled")
    await tasks()
    return result


# Register due-source runner on the lightweight periodic scheduler
sources_scheduler.register_runner(_scheduled_fetch_due_runner)


def get_health_summary(db: Session) -> dict[str, Any]:
    """Return per-RSS health counts, material pool total, and latest 30 fetch run logs."""
    rss_sources = list(
        db.scalars(select(Source).where(Source.source_type == "rss")).all()
    )
    total_materials = int(db.scalar(select(func.count(Material.id)).where(Material.fetched_at >= pool_start())) or 0)
    cleanup = db.get(RuntimeKV, MARKER)
    state = state_store.load_state(db=db)
    health_map = state["source_health"]

    healthy_count = 0
    failing_count = 0
    untested_count = 0

    for src in rss_sources:
        info = health_map.get(str(src.id))
        if not info or not info.get("last_status"):
            untested_count += 1
        elif info.get("last_status") == "failed":
            failing_count += 1
        else:
            healthy_count += 1

    return {
        "total_rss": len(rss_sources),
        "total_materials": total_materials,
        "pool_day": today_str(),
        "cleanup_day": cleanup.value.get("day") if cleanup else None,
        "expired_deleted": cleanup.value.get("deleted", 0) if cleanup else 0,
        "images_deleted": cleanup.value.get("images_deleted", 0) if cleanup else 0,
        "healthy_count": healthy_count,
        "failing_count": failing_count,
        "untested_count": untested_count,
        "recent_runs": list(state["fetch_history"]),
    }


def _collect_opml_outlines(
    element: ET.Element,
    folder_tags: list[str],
    entries: list[dict[str, Any]],
) -> None:
    for child in element:
        tag_name = child.tag.rsplit("}", 1)[-1].lower()
        if tag_name != "outline":
            _collect_opml_outlines(child, folder_tags, entries)
            continue

        attrs_lower = {k.lower(): (v or "").strip() for k, v in child.attrib.items()}
        xml_url = attrs_lower.get("xmlurl", "")
        label = attrs_lower.get("title") or attrs_lower.get("text") or ""

        if xml_url:
            parsed_url = urlparse(xml_url)
            fallback_name = parsed_url.netloc.removeprefix("www.") or xml_url[:60]
            entries.append(
                {
                    "name": (label or fallback_name)[:200],
                    "url": xml_url[:1000],
                    "tags": list(folder_tags) if folder_tags else ["OPML导入"],
                }
            )
            continue

        next_tags = [*folder_tags, label] if label else list(folder_tags)
        _collect_opml_outlines(child, next_tags, entries)


def import_opml(db: Session, payload: OpmlImportRequest) -> dict[str, Any]:
    """Parse OPML 1.0/2.0 XML and batch-import deduplicated RSS sources."""
    try:
        root = parse_xml_resilient(payload.opml_xml)
    except ET.ParseError as exc:
        raise HTTPException(status_code=400, detail=f"OPML XML 格式无效：{exc}") from exc

    entries: list[dict[str, Any]] = []
    _collect_opml_outlines(root, [], entries)
    if not entries:
        raise HTTPException(
            status_code=400,
            detail="未在 OPML 中找到包含 xmlUrl 的有效 RSS 订阅条目。",
        )

    existing_sources = db.scalars(select(Source).where(Source.source_type == "rss")).all()
    existing_norm_urls = {_normalize_url(src.url) for src in existing_sources if src.url}

    now = _utcnow()
    imported_sources: list[Source] = []
    skipped_urls: list[str] = []

    for entry in entries:
        parsed_entry_url = urlparse(entry["url"])
        if parsed_entry_url.scheme.lower() not in ("http", "https") or not parsed_entry_url.netloc:
            skipped_urls.append(entry["url"])
            continue
        norm_url = _normalize_url(entry["url"])
        if not norm_url or norm_url in existing_norm_urls:
            skipped_urls.append(entry["url"])
            continue

        existing_norm_urls.add(norm_url)
        src = Source(
            name=entry["name"],
            source_type=SourceType.RSS.value,
            url=entry["url"],
            fetch_interval_minutes=payload.default_interval_minutes,
            tags=list(dict.fromkeys(entry["tags"]))[:6],
            ip_topic=payload.default_ip_topic,
            weight=payload.default_weight,
            is_active=True,
            last_fetched_at=None,
            created_at=now,
            updated_at=now,
        )
        db.add(src)
        imported_sources.append(src)

    db.commit()
    for src in imported_sources:
        db.refresh(src)

    return {
        "total_found": len(entries),
        "imported_count": len(imported_sources),
        "skipped_count": len(skipped_urls),
        "sources": [
            serialize_source(src, material_count=0, health=None, now=now)
            for src in imported_sources
        ],
        "skipped_urls": skipped_urls,
    }


def export_opml(db: Session) -> dict[str, Any]:
    """Export configured RSS sources as clean OPML 2.0 XML grouped by primary tag."""
    rss_sources = list(
        db.scalars(
            select(Source)
            .where(Source.source_type == "rss")
            .order_by(Source.id.asc())
        ).all()
    )

    opml_root = ET.Element("opml", {"version": "2.0"})
    head = ET.SubElement(opml_root, "head")
    title_el = ET.SubElement(head, "title")
    title_el.text = "ContentForge 信息源订阅列表"
    date_el = ET.SubElement(head, "dateCreated")
    date_el.text = _utcnow().strftime("%a, %d %b %Y %H:%M:%S GMT")

    body = ET.SubElement(opml_root, "body")
    grouped: dict[str, list[Source]] = {}
    for src in rss_sources:
        if not (src.url or "").strip():
            continue
        folder = str(src.tags[0]).strip() if src.tags else "默认订阅"
        grouped.setdefault(folder or "默认订阅", []).append(src)

    exported_count = 0
    for folder_name, group_sources in grouped.items():
        folder_el = ET.SubElement(body, "outline", {"text": folder_name, "title": folder_name})
        for src in group_sources:
            ET.SubElement(
                folder_el,
                "outline",
                {
                    "type": "rss",
                    "text": src.name,
                    "title": src.name,
                    "xmlUrl": src.url,
                },
            )
            exported_count += 1

    ET.indent(opml_root, space="  ")
    xml_body = ET.tostring(opml_root, encoding="unicode")
    opml_xml = f'<?xml version="1.0" encoding="UTF-8"?>\n{xml_body}\n'
    return {
        "filename": "contentforge-sources.opml",
        "opml_xml": opml_xml,
        "source_count": exported_count,
    }


def list_materials(
    db: Session,
    source_id: int | None = None,
    q: str | None = None,
    tag: str | None = None,
    hours: int | None = None,
    only_manual: bool = False,
    limit: int = 100,
    include_content: bool = True,
) -> list[dict[str, Any]]:
    has_tag_filter = bool(tag and tag.strip())
    has_q_filter = bool(q and q.strip())
    now = _utcnow()
    cutoff = pool_start(now)
    if hours is not None:
        cutoff = max(cutoff, now - timedelta(hours=hours))

    ranks = _rankings(db)
    source = db.get(Source, source_id) if source_id is not None else None
    hot_only = source is not None and source.url == AIHOT_HOT_URL

    if not include_content and not has_tag_filter and not has_q_filter and not hot_only:
        proj_stmt = select(
            Material.id,
            Material.source_id,
            Material.title,
            Material.url,
            Material.summary,
            Material.source_name,
            Material.tags,
            Material.published_at,
            Material.fetched_at,
            Material.is_manual,
            func.length(Material.content).label("content_length"),
        )
        if source_id is not None:
            proj_stmt = proj_stmt.where(Material.source_id == source_id)
        if only_manual:
            proj_stmt = proj_stmt.where(Material.is_manual.is_(True))
        proj_stmt = (
            proj_stmt.where(Material.fetched_at >= cutoff)
            .order_by(Material.fetched_at.desc(), Material.id.desc())
            .limit(limit)
        )
        proj_rows = list(db.execute(proj_stmt).all())
        return [_with_rank(serialize_material_row(row), ranks) for row in proj_rows]

    stmt = select(Material)
    if hot_only:
        stmt = stmt.where(Material.id.in_([mid for mid, rank in ranks.items() if rank.source_id == source_id]))
    elif source_id is not None:
        stmt = stmt.where(Material.source_id == source_id)
    if only_manual:
        stmt = stmt.where(Material.is_manual.is_(True))
    stmt = stmt.where(Material.fetched_at >= cutoff).order_by(
        Material.fetched_at.desc(), Material.id.desc()
    )
    rows = list(db.scalars(stmt).all())
    if hot_only:
        rows.sort(key=lambda row: ranks[row.id].rank)

    if tag and tag.strip():
        target_tag = tag.strip().lower()
        rows = [
            row
            for row in rows
            if any(str(t).strip().lower() == target_tag for t in (row.tags or []))
        ]

    if q and q.strip():
        needle = q.strip().lower()
        rows = [
            row
            for row in rows
            if needle in (row.title or "").lower()
            or needle in (row.summary or "").lower()
            or needle in (row.content or "").lower()
            or needle in (row.source_name or "").lower()
            or any(needle in str(t).lower() for t in (row.tags or []))
        ]

    return [
        _with_rank(serialize_material(row, include_content=include_content), ranks) for row in rows[:limit]
    ]


def _score_manual_relevance(title: str, content: str, tags: list[str]) -> int:
    haystack = f"{title} {content} {' '.join(tags)}".lower()
    matched = sum(1 for kw in settings.DEFAULT_IP_KEYWORDS if kw.lower() in haystack)
    return max(60, min(98, 65 + matched * 8))


def _create_manual_topic_for_material(
    db: Session,
    material: Material,
    *,
    why_text: str,
    now: datetime,
) -> TopicBriefing:
    default_template = db.scalar(
        select(Template)
        .where(Template.status == "active")
        .order_by(Template.id.asc())
        .limit(1)
    )
    topic = TopicBriefing(
        title=material.title,
        one_line_summary=material.summary or material.content[:160],
        why_worth_writing=why_text,
        source_count=1,
        heat_score=82,
        timeliness_score=95,
        relevance_score=_score_manual_relevance(
            material.title,
            material.content,
            list(material.tags or []),
        ),
        recommended_template_id=default_template.id if default_template else None,
        status="selected",
        is_manual=True,
        merged_from_ids=[],
        briefing_date=today_str(),
        created_at=now,
        updated_at=now,
    )
    db.add(topic)
    db.flush()

    link = TopicMaterialLink(
        topic_id=topic.id,
        material_id=material.id,
        created_at=now,
    )
    db.add(link)
    return topic


async def create_manual_material(db: Session, payload: ManualMaterialCreate) -> dict[str, Any]:
    title = payload.title
    url = payload.url
    content = payload.content
    summary = payload.summary
    source_name = payload.source_name or "手动录入"
    tags = list(payload.tags or [])

    if url and (not content or not title):
        extracted = await extract_webpage(url)
        if extracted["success"]:
            title = title or extracted["title"]
            content = content or extracted["content"]
            summary = summary or extracted["summary"]
            if source_name == "手动录入" and extracted["source_name"]:
                source_name = extracted["source_name"]
            if not tags and extracted["suggested_tags"]:
                tags = list(extracted["suggested_tags"])
        else:
            parsed = urlparse(url)
            domain = (parsed.netloc or "").removeprefix("www.") or "网页链接"
            title = title or f"来自 {domain} 的网页素材"
            err_hint = extracted.get("error") or "目标站点暂不支持直接抓取"
            content = content or (
                f"原网页链接：{url}\n"
                f"（自动正文提取未成功：{err_hint}。已保留原文链接入库，可点击链接核验或补充正文。）"
            )

    recent_materials = list(
        db.scalars(
            select(Material)
            .where(Material.fetched_at >= pool_start())
            .order_by(Material.fetched_at.desc(), Material.id.desc())
            .limit(RECENT_DEDUP_WINDOW)
        ).all()
    )
    matched_mat, dedup_reason, dedup_similarity, matched_title = _find_duplicate_match(
        db=db,
        title=title,
        url=url,
        recent_materials=recent_materials,
        seen_url_map={},
        seen_batch_titles=[],
    )

    now = _utcnow()
    deduplicated = False
    if matched_mat is not None and matched_mat.id is not None:
        material = matched_mat
        deduplicated = True
    else:
        final_summary = summary or content[:180]
        material = Material(
            source_id=None,
            title=title,
            url=url,
            summary=final_summary,
            content=content,
            source_name=source_name,
            tags=tags or ["手动补料"],
            published_at=now,
            fetched_at=now,
            url_hash=compute_url_hash(url),
            title_fingerprint=compute_title_fingerprint(title),
            is_manual=True,
            created_at=now,
        )
        db.add(material)
        db.flush()

    created_topic_id: int | None = None
    if payload.create_topic_directly:
        topic = _create_manual_topic_for_material(
            db,
            material,
            why_text="手动补料并指定直通写稿的高优先素材，可立即进入成稿工作台核验并生成初稿。",
            now=now,
        )
        created_topic_id = topic.id

    db.commit()
    db.refresh(material)

    return {
        "material": serialize_material(material),
        "created_topic_id": created_topic_id,
        "deduplicated": deduplicated,
        "dedup_reason": dedup_reason if deduplicated else None,
        "dedup_similarity": dedup_similarity if deduplicated else None,
        "matched_title": matched_title if deduplicated else None,
    }


def update_material(db: Session, material_id: int, payload: MaterialUpdate) -> dict[str, Any]:
    """Update a raw material in-place and refresh dedup hashes."""
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail=f"原始素材 #{material_id} 不存在")

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if value is not None:
            setattr(material, field, value)

    if "url" in updates:
        material.url_hash = compute_url_hash(material.url)
    if "title" in updates:
        material.title_fingerprint = compute_title_fingerprint(material.title)

    db.commit()
    db.refresh(material)
    return serialize_material(material)


async def enrich_material_content(db: Session, material_id: int) -> dict[str, Any]:
    """Fetch original article URL to enrich an existing material with full readable text."""
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail=f"原始素材 #{material_id} 不存在")

    url = (material.url or "").strip()
    if not url:
        return {
            "material": serialize_material(material),
            "enriched": False,
            "added_chars": 0,
            "error": "该素材缺少原文链接，无法抓取全文。",
        }

    extracted = await extract_webpage(url)
    if not extracted.get("success"):
        return {
            "material": serialize_material(material),
            "enriched": False,
            "added_chars": 0,
            "error": extracted.get("error") or "未能从原文链接提取有效正文。",
        }

    old_content = (material.content or "").strip()
    new_content = (extracted.get("content") or "").strip()
    is_placeholder = "自动正文提取未成功" in old_content

    if new_content and (len(new_content) > len(old_content) or is_placeholder):
        added_chars = max(0, len(new_content) - (0 if is_placeholder else len(old_content)))
        material.content = new_content
        if (not (material.summary or "").strip() or is_placeholder) and extracted.get("summary"):
            material.summary = str(extracted["summary"])[:300]
        if extracted.get("suggested_tags"):
            merged_tags = list(
                dict.fromkeys([*(material.tags or []), *(extracted["suggested_tags"] or [])])
            )[:6]
            material.tags = merged_tags
        db.commit()
        db.refresh(material)
        return {
            "material": serialize_material(material),
            "enriched": True,
            "added_chars": added_chars,
            "error": None,
        }

    return {
        "material": serialize_material(material),
        "enriched": False,
        "added_chars": 0,
        "error": None,
    }


def delete_material(db: Session, material_id: int) -> dict[str, Any]:
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail=f"原始素材 #{material_id} 不存在")

    affected_topic_ids = set(
        db.scalars(
            select(TopicMaterialLink.topic_id).where(TopicMaterialLink.material_id == material_id)
        ).all()
    )
    db.execute(delete(TopicMaterialLink).where(TopicMaterialLink.material_id == material_id))
    db.delete(material)
    db.flush()

    for topic_id in affected_topic_ids:
        topic = db.get(TopicBriefing, topic_id)
        if topic is not None:
            remaining = db.scalar(
                select(func.count(TopicMaterialLink.id)).where(
                    TopicMaterialLink.topic_id == topic_id
                )
            )
            topic.source_count = int(remaining or 0)

    db.commit()
    return {"deleted": True, "id": material_id}


def material_to_topic(db: Session, material_id: int) -> dict[str, Any]:
    material = db.get(Material, material_id)
    if material is None:
        raise HTTPException(status_code=404, detail=f"原始素材 #{material_id} 不存在")

    now = _utcnow()
    topic = _create_manual_topic_for_material(
        db,
        material,
        why_text="从原始素材池直接发起写稿的高价值素材，已关联原文溯源进入成稿工作台。",
        now=now,
    )
    db.commit()
    db.refresh(topic)
    return {
        "topic_id": topic.id,
        "material_id": material.id,
        "title": topic.title,
    }


async def test_feed_endpoint(url: str) -> dict[str, Any]:
    if url.strip() == AIHOT_HOT_URL:
        items, mode, error, _ = await _fetch_feed_items(Source(url=AIHOT_HOT_URL))
        return {
            "reachable": mode == "live", "feed_title": "AIHOT · 热点榜 Top 10",
            "feed_format": "aihot", "item_count": len(items), "error": error,
            "sample_items": [dict(item, published_at=None) for item in items[:3]],
        }
    return await test_rss_feed(url)


async def parse_url_endpoint(url: str) -> dict[str, Any]:
    return await extract_webpage(url)


def get_scheduler_status(db: Session) -> dict[str, Any]:
    return sources_scheduler.get_status(db)


def toggle_scheduler(
    db: Session,
    *,
    enabled: bool,
    tick_seconds: int | None = None,
) -> dict[str, Any]:
    return sources_scheduler.set_enabled(enabled=enabled, tick_seconds=tick_seconds, db=db)
