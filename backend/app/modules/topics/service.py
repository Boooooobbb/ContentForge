"""Business logic for Module 2: Topics (AIHOT 前四名与历史选题管理)."""

from __future__ import annotations

import hashlib
import re
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlparse

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.models import (
    Article,
    HotRank,
    Material,
    RuntimeKV,
    Source,
    Template,
    TopicBriefing,
    TopicMaterialLink,
    pool_start,
    today_str,
    utcnow,
)
from app.core.responses import ArticleStatus, TemplateStatus, TopicStatus
from app.core.seed import AIHOT_HOT_URL
from app.modules.sources import service as sources
from app.modules.topics import scoring
from app.modules.topics.schemas import (
    ManualTopicCreate,
    TopicMergeRequest,
    TopicStrategyUpdate,
    TopicUpdate,
)

VALID_TOPIC_SORTS = {"recent", "heat", "balanced", "timeliness", "relevance", "depth", "diversity", "novelty"}
_STRATEGY_KEY = "topics_screening_config"
_LAST_RUN_KEY = "topics_last_screening_run"
_FEEDBACK_STATUSES = (TopicStatus.STARRED.value, TopicStatus.IGNORED.value)
_NOVELTY_STATUSES = (
    TopicStatus.DRAFTED.value,
    "published",
    TopicStatus.IGNORED.value,
    TopicStatus.SELECTED.value,
)


def _lock_runtime_state(db: Session, key: str, now: datetime) -> RuntimeKV:
    # UPDATE holds the write lock and starts an outer transaction on SQLite before SAVEPOINT.
    touch = (
        update(RuntimeKV)
        .where(RuntimeKV.key == key)
        .values(updated_at=now)
        .execution_options(synchronize_session=False)
    )
    if db.execute(touch).rowcount:
        return db.get_one(RuntimeKV, key, populate_existing=True)

    row = RuntimeKV(key=key, value={}, updated_at=now)
    try:
        with db.begin_nested():
            db.add(row)
    except IntegrityError:
        # A concurrent first writer won the insert. The savepoint kept the transaction alive.
        db.execute(touch)
        row = db.get(RuntimeKV, key, populate_existing=True)
        if row is None:
            raise
    return row


def _load_strategy(db: Session) -> dict[str, Any]:
    row = db.get(RuntimeKV, _STRATEGY_KEY)
    return scoring.normalize_strategy(
        row.value if row is not None else None, settings.DEFAULT_IP_KEYWORDS
    )


def _public_strategy(strategy: dict[str, Any]) -> dict[str, Any]:
    return {key: strategy[key] for key in scoring.DEFAULT_SCREENING_STRATEGY}


def get_screening_strategy(db: Session) -> dict[str, Any]:
    strategy = _load_strategy(db)
    last_run = db.get(RuntimeKV, _LAST_RUN_KEY)
    return {
        "strategy": _public_strategy(strategy),
        "presets": list(scoring.STRATEGY_PRESETS.values()),
        "feedback_profile": _feedback_profile(db),
        "last_run": last_run.value if last_run is not None else None,
    }


def update_screening_strategy(db: Session, payload: TopicStrategyUpdate) -> dict[str, Any]:
    row = _lock_runtime_state(db, _STRATEGY_KEY, utcnow())
    strategy = scoring.normalize_strategy(row.value, settings.DEFAULT_IP_KEYWORDS)
    patch = payload.model_dump(exclude_none=True)
    if patch.get("preset", strategy["preset"]) != strategy["preset"]:
        strategy.pop("weights")
    elif "weights" in patch:
        patch["weights"] = {**strategy["weights"], **patch["weights"]}

    normalized = scoring.normalize_strategy(strategy | patch, settings.DEFAULT_IP_KEYWORDS)
    row.value = _public_strategy(normalized)
    db.commit()
    return get_screening_strategy(db)


def _compute_url_hash(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if parsed.scheme and parsed.netloc:
        path = parsed.path.rstrip("/")
        query = f"?{parsed.query}" if parsed.query else ""
        norm = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}{path}{query}"
    else:
        norm = cleaned.rstrip("/")
    return hashlib.sha256(norm.encode()).hexdigest()


def _normalize_title(title: str) -> str:
    return re.sub(r"[\W_]+", "", title.lower())


def _compute_title_fingerprint(title: str) -> str:
    return hashlib.sha256(_normalize_title(title).encode()).hexdigest()[:32]


def _material_for_scoring(material: Material, weight: int | None = None) -> dict[str, Any]:
    return {
        "id": material.id,
        "source_id": material.source_id,
        "title": material.title,
        "url": material.url,
        "source_name": material.source_name,
        "summary": material.summary,
        "content": material.content,
        "tags": list(material.tags or []),
        "published_at": material.published_at.isoformat() if material.published_at else None,
        "fetched_at": material.fetched_at.isoformat() if material.fetched_at else None,
        "is_manual": material.is_manual,
        "weight": weight,
    }


def _load_topic_materials(
    db: Session, topic_ids: list[int]
) -> dict[int, dict[int, dict[str, Any]]]:
    materials: dict[int, dict[int, dict[str, Any]]] = {topic_id: {} for topic_id in topic_ids}
    if not topic_ids:
        return materials
    rows = db.execute(
        select(TopicMaterialLink.topic_id, Material, Source.weight)
        .join(Material, Material.id == TopicMaterialLink.material_id)
        .outerjoin(Source, Source.id == Material.source_id)
        .where(TopicMaterialLink.topic_id.in_(topic_ids))
        .order_by(TopicMaterialLink.id)
    )
    for topic_id, material, weight in rows:
        materials[topic_id][material.id] = _material_for_scoring(material, weight)
    return materials


def _topic_text(topic: TopicBriefing) -> dict[str, Any]:
    return {
        "id": topic.id,
        "status": topic.status,
        "title": topic.title,
        "one_line_summary": topic.one_line_summary,
    }


def _feedback_profile(db: Session) -> dict[str, Any]:
    topic_rows = db.execute(
        select(
            TopicBriefing.id,
            TopicBriefing.status,
            TopicBriefing.title,
            TopicBriefing.one_line_summary,
        )
        .where(TopicBriefing.status.in_(_FEEDBACK_STATUSES))
        .order_by(TopicBriefing.id.desc())
    ).all()
    if not topic_rows:
        return scoring.extract_feedback_profile([])

    topic_ids = [int(row.id) for row in topic_rows]
    mat_rows = db.execute(
        select(TopicMaterialLink.topic_id, Material.id, Material.title, Material.tags)
        .join(Material, Material.id == TopicMaterialLink.material_id)
        .where(TopicMaterialLink.topic_id.in_(topic_ids))
        .order_by(TopicMaterialLink.id)
    ).all()
    mats_by_topic: dict[int, list[dict[str, Any]]] = {tid: [] for tid in topic_ids}
    for topic_id, material_id, material_title, material_tags in mat_rows:
        mats_by_topic[int(topic_id)].append(
            {
                "id": int(material_id),
                "title": material_title,
                "tags": list(material_tags or []),
            }
        )

    return scoring.extract_feedback_profile(
        [
            {
                "id": int(row.id),
                "status": row.status,
                "title": row.title,
                "one_line_summary": row.one_line_summary,
                "materials": mats_by_topic[int(row.id)],
            }
            for row in topic_rows
        ]
    )


def _novelty_references(
    db: Session, strategy: dict[str, Any], now: datetime
) -> list[dict[str, Any]]:
    cutoff = now - timedelta(days=strategy["novelty_lookback_days"])
    rows = db.execute(
        select(
            TopicBriefing.id,
            TopicBriefing.status,
            TopicBriefing.title,
            TopicBriefing.one_line_summary,
        )
        .where(
            TopicBriefing.status.in_(_NOVELTY_STATUSES),
            TopicBriefing.updated_at >= cutoff,
        )
        .order_by(TopicBriefing.updated_at.desc(), TopicBriefing.id.desc())
    ).all()
    return [
        {
            "id": int(row.id),
            "status": row.status,
            "title": row.title,
            "one_line_summary": row.one_line_summary,
        }
        for row in rows
    ]


def _build_template_track_record_map(db: Session) -> dict[int, int]:
    """Derive 0..100 historical quality signal per template from published articles."""
    rows = db.execute(
        select(Article.template_id, Article.self_rating).where(
            Article.status == ArticleStatus.PUBLISHED.value,
            Article.template_id.is_not(None),
        )
    ).all()

    return scoring.compute_bayesian_track_record([(tpl_id, rating) for tpl_id, rating in rows])


def _apply_diversity_sort(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Round-robin pick strongest candidates across complementary angles first."""
    ordered = sorted(
        items,
        key=lambda x: (-int(x.get("composite_score", 0)), -int(x.get("heat_score", 0)), -int(x.get("id", 0))),
    )
    buckets: dict[str, list[dict[str, Any]]] = {}
    dim_order: list[str] = []
    for item in ordered:
        dim = str(item.get("recommendation_dimension") or "ip_fit")
        if dim not in buckets:
            buckets[dim] = []
            dim_order.append(dim)
        buckets[dim].append(item)

    result: list[dict[str, Any]] = []
    while len(result) < len(ordered):
        progressed = False
        for dim in dim_order:
            bucket = buckets[dim]
            if bucket:
                result.append(bucket.pop(0))
                progressed = True
        if not progressed:
            break
    return result


def _enrich_topics(
    db: Session,
    topics: list[TopicBriefing],
    *,
    include_content: bool = True,
    score: bool = True,
) -> list[dict[str, Any]]:
    if not topics:
        return []

    topic_ids = [t.id for t in topics]
    template_ids = {t.recommended_template_id for t in topics if t.recommended_template_id}

    template_map: dict[int, Template] = {}
    if template_ids:
        templates = db.scalars(select(Template).where(Template.id.in_(template_ids))).all()
        template_map = {tpl.id: tpl for tpl in templates}

    now = utcnow()
    if score:
        strategy = _load_strategy(db)
        feedback = _feedback_profile(db)
        references = _novelty_references(db, strategy, now)
        track_record_map = _build_template_track_record_map(db)
    materials_by_topic = _load_topic_materials(db, topic_ids)

    enriched: list[dict[str, Any]] = []
    for topic in topics:
        linked_mats = list(materials_by_topic[topic.id].values())
        tpl = template_map.get(topic.recommended_template_id) if topic.recommended_template_id else None
        category = tpl.category if tpl else None
        topic_data = {
            **_topic_text(topic),
            "why_worth_writing": topic.why_worth_writing,
            "source_count": max(topic.source_count, len(linked_mats)),
            "heat_score": topic.heat_score,
            "timeliness_score": topic.timeliness_score,
            "relevance_score": topic.relevance_score,
            "recommended_template_id": topic.recommended_template_id,
            "recommended_template_name": tpl.name if tpl else None,
            "recommended_template_category": category,
            "is_manual": topic.is_manual,
            "merged_from_ids": list(topic.merged_from_ids or []),
            "briefing_date": topic.briefing_date,
            "materials": [
                {
                    **{key: value for key, value in material.items() if key != "weight"},
                    "content": material.get("content", "") if include_content else "",
                    "content_length": len(material.get("content") or ""),
                }
                for material in linked_mats
            ],
            "created_at": topic.created_at.isoformat() if topic.created_at else None,
            "updated_at": topic.updated_at.isoformat() if topic.updated_at else None,
        }
        if not score:
            enriched.append(topic_data)
            continue
        recommendation = scoring.evaluate_topic_scientific(
            topic_data=topic_data,
            linked_mats=linked_mats,
            template_category=category,
            track_record=track_record_map.get(tpl.id, 65) if tpl else 65,
            strategy=strategy,
            feedback_profile=feedback,
            recent_reference_topics=references,
            now=now,
        )
        enriched.append(topic_data | recommendation)
    return enriched


def _list_topics_lite(db: Session, topics: list[TopicBriefing]) -> list[dict[str, Any]]:
    if not topics:
        return []
    template_ids = {t.recommended_template_id for t in topics if t.recommended_template_id}
    tpl_meta: dict[int, tuple[str, str]] = {}
    if template_ids:
        rows = db.execute(
            select(Template.id, Template.name, Template.category).where(
                Template.id.in_(template_ids)
            )
        ).all()
        tpl_meta = {int(tid): (name, category) for tid, name, category in rows}

    lite_items: list[dict[str, Any]] = []
    for topic in topics:
        tpl_info = (
            tpl_meta.get(topic.recommended_template_id)
            if topic.recommended_template_id is not None
            else None
        )
        lite_items.append(
            {
                **_topic_text(topic),
                "why_worth_writing": topic.why_worth_writing,
                "source_count": topic.source_count,
                "heat_score": topic.heat_score,
                "timeliness_score": topic.timeliness_score,
                "relevance_score": topic.relevance_score,
                "recommended_template_id": topic.recommended_template_id,
                "recommended_template_name": tpl_info[0] if tpl_info else None,
                "recommended_template_category": tpl_info[1] if tpl_info else None,
                "is_manual": topic.is_manual,
                "merged_from_ids": list(topic.merged_from_ids or []),
                "briefing_date": topic.briefing_date,
                "materials": [],
                "created_at": topic.created_at.isoformat() if topic.created_at else None,
                "updated_at": topic.updated_at.isoformat() if topic.updated_at else None,
            }
        )
    return lite_items


def list_topics(
    db: Session,
    status: str | None = None,
    briefing_date: str | None = None,
    sort_by: str | None = None,
    *,
    include_content: bool = True,
    lite: bool = False,
) -> list[dict[str, Any]]:
    normalized_sort = (sort_by or "heat").strip().lower()
    if normalized_sort not in VALID_TOPIC_SORTS:
        raise HTTPException(status_code=400, detail=f"无效的选题排序维度: {sort_by}")

    stmt = select(TopicBriefing)
    if status and status.strip() and status.strip().lower() != "all":
        normalized_status = status.strip()
        valid_statuses = {item.value for item in TopicStatus}
        if normalized_status not in valid_statuses:
            raise HTTPException(status_code=400, detail=f"无效的话题状态: {normalized_status}")
        stmt = stmt.where(TopicBriefing.status == normalized_status)
    if briefing_date and briefing_date.strip():
        stmt = stmt.where(TopicBriefing.briefing_date == briefing_date.strip())

    stmt = stmt.order_by(TopicBriefing.heat_score.desc(), TopicBriefing.id.desc())
    topics = list(db.scalars(stmt).all())
    if lite:
        lite_items = _list_topics_lite(db, topics)
        if normalized_sort == "timeliness":
            lite_items.sort(key=lambda x: (-int(x["timeliness_score"]), -int(x["heat_score"]), -int(x["id"])))
        elif normalized_sort == "relevance":
            lite_items.sort(key=lambda x: (-int(x["relevance_score"]), -int(x["heat_score"]), -int(x["id"])))
        return lite_items

    if normalized_sort == "recent":
        topics.sort(key=lambda topic: topic.id, reverse=True)
        return _enrich_topics(db, topics, include_content=include_content, score=False)
    enriched = _enrich_topics(db, topics, include_content=include_content)

    if normalized_sort == "heat":
        return enriched
    if normalized_sort == "balanced":
        return sorted(
            enriched,
            key=lambda x: (-int(x["composite_score"]), -int(x["heat_score"]), -int(x["id"])),
        )
    if normalized_sort == "timeliness":
        return sorted(
            enriched,
            key=lambda x: (
                -int(x["timeliness_score"]),
                -int(x["composite_score"]),
                -int(x["id"]),
            ),
        )
    if normalized_sort == "relevance":
        return sorted(
            enriched,
            key=lambda x: (
                -int(x["relevance_score"]),
                -int(x["composite_score"]),
                -int(x["id"]),
            ),
        )
    if normalized_sort == "depth":
        return sorted(
            enriched,
            key=lambda x: (
                -int(x["dimension_scores"]["depth"]),
                -int(x["composite_score"]),
                -int(x["id"]),
            ),
        )
    if normalized_sort == "novelty":
        return sorted(
            enriched,
            key=lambda x: (
                -int(x["scientific_signals"]["novelty"]),
                -int(x["composite_score"]),
                -int(x["id"]),
            ),
        )
    return _apply_diversity_sort(enriched)


def get_topic(db: Session, topic_id: int) -> dict[str, Any]:
    topic = db.get(TopicBriefing, topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail=f"话题简报 #{topic_id} 不存在")
    return _enrich_topics(db, [topic])[0]


async def ranked_topics(db: Session, *, refresh: bool = False) -> list[dict[str, Any]]:
    """One editable briefing per ranked material per Beijing day. Never backfill gaps."""
    source = db.scalar(
        select(Source).where(Source.url == AIHOT_HOT_URL, Source.is_active.is_(True))
        .order_by(Source.id).limit(1)
    )
    if source is None:
        return []
    if refresh:
        result = await sources.fetch_source(db, source.id)
        if result["fetch_mode"] == "failed":
            raise HTTPException(status_code=502, detail=result.get("error_message") or "热点榜同步失败")

    now = utcnow()
    day = today_str(now)
    state = _lock_runtime_state(db, "topics:aihot", now)
    mapping = dict(state.value.get("topics", {})) if state.value.get("day") == day else {}
    generated = dict(state.value.get("headlines", {})) if state.value.get("day") == day else {}
    ranked = db.execute(
        select(HotRank, Material)
        .join(Material, Material.id == HotRank.material_id)
        .where(
            HotRank.source_id == source.id,
            HotRank.rank.between(1, 4),
            HotRank.synced_at >= pool_start(now),
            Material.fetched_at >= pool_start(now),
        )
        .order_by(HotRank.rank)
    ).all()
    headlines = db.get(RuntimeKV, f"aihot:headlines:{source.id}")
    template_id = db.scalar(
        select(Template.id).where(Template.status == TemplateStatus.ACTIVE.value)
        .order_by((Template.category == "quick_comment").desc(), Template.id).limit(1)
    )
    topics = []
    for rank, material in ranked:
        key = str(material.id)
        topic = db.get(TopicBriefing, mapping[key]) if key in mapping else None
        title = ((headlines.value.get(key) if headlines else None) or material.title)[:300]
        if topic is None:
            topic = TopicBriefing(
                title=title, one_line_summary=material.summary, briefing_date=day,
                recommended_template_id=template_id, source_count=1,
            )
            db.add(topic)
            db.flush()
            db.add(TopicMaterialLink(topic_id=topic.id, material_id=material.id))
            mapping[key] = topic.id
            generated[key] = title
        elif topic.title == generated.get(key) and topic.status == TopicStatus.PENDING.value:
            # Follow headline changes only while the editor has left the title untouched.
            topic.title = title
            generated[key] = title
        topics.append(topic)
    state.value = {"day": day, "topics": mapping, "headlines": generated}
    db.flush()
    items = _enrich_topics(db, topics, score=False)
    for item, (rank, _) in zip(items, ranked, strict=True):
        item["aihot_rank"] = rank.rank
        item["aihot_source_count"] = rank.source_count
        item["aihot_latest"] = rank.latest
    db.commit()
    return items


def create_manual_topic(db: Session, payload: ManualTopicCreate) -> dict[str, Any]:
    now = utcnow()
    summary = payload.one_line_summary or payload.content[:180]

    template_id = payload.recommended_template_id
    if template_id is not None:
        template = db.get(Template, template_id)
        if template is None:
            raise HTTPException(
                status_code=404,
                detail=f"推荐模板 #{template_id} 不存在",
            )
    else:
        template = db.scalar(
            select(Template)
            .where(Template.status == TemplateStatus.ACTIVE.value)
            .order_by(Template.id.asc())
            .limit(1)
        )

    material = Material(
        source_id=None,
        title=payload.title,
        url=payload.url,
        summary=summary,
        content=payload.content,
        source_name="手动选题插队",
        tags=["人工插队"],
        published_at=now,
        fetched_at=now,
        url_hash=_compute_url_hash(payload.url),
        title_fingerprint=_compute_title_fingerprint(payload.title),
        is_manual=True,
        created_at=now,
    )
    db.add(material)
    db.flush()

    scores = scoring.compute_scientific_rule_scores(
        title=payload.title,
        summary=summary,
        materials=[_material_for_scoring(material)],
        source_weights={},
        strategy=_load_strategy(db),
        template_category=template.category if template else None,
        now=now,
    )

    topic = TopicBriefing(
        title=payload.title,
        one_line_summary=summary,
        why_worth_writing=(
            payload.why_worth_writing
            or "人工插队新建的突发重点选题，跳过采集聚类直通成稿工作台。"
        ),
        source_count=1,
        heat_score=max(scores["heat_score"], 80),
        timeliness_score=max(scores["timeliness_score"], 92),
        relevance_score=scores["relevance_score"],
        recommended_template_id=template.id if template else None,
        status=TopicStatus.SELECTED.value,
        is_manual=True,
        merged_from_ids=[],
        briefing_date=today_str(),
        created_at=now,
        updated_at=now,
    )
    db.add(topic)
    db.flush()

    db.add(
        TopicMaterialLink(
            topic_id=topic.id,
            material_id=material.id,
            created_at=now,
        )
    )
    db.commit()
    db.refresh(topic)
    return _enrich_topics(db, [topic])[0]


def update_topic(db: Session, topic_id: int, payload: TopicUpdate) -> dict[str, Any]:
    topic = db.get(TopicBriefing, topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail=f"话题简报 #{topic_id} 不存在")

    updates = payload.model_dump(exclude_unset=True)
    if "recommended_template_id" in updates and updates["recommended_template_id"] is not None:
        tpl = db.get(Template, updates["recommended_template_id"])
        if tpl is None:
            raise HTTPException(
                status_code=404,
                detail=f"模板 #{updates['recommended_template_id']} 不存在",
            )

    for field, value in updates.items():
        if field == "status" and value is not None:
            setattr(topic, field, value.value if hasattr(value, "value") else str(value))
        else:
            setattr(topic, field, value)

    topic.updated_at = utcnow()
    db.commit()
    db.refresh(topic)
    return _enrich_topics(db, [topic])[0]


def merge_topics(db: Session, payload: TopicMergeRequest) -> dict[str, Any]:
    if payload.source_topic_id == payload.target_topic_id:
        raise HTTPException(status_code=400, detail="不能将同一条话题简报合并到自身")

    source_topic = db.get(TopicBriefing, payload.source_topic_id)
    if source_topic is None:
        raise HTTPException(
            status_code=404,
            detail=f"被合并源话题 #{payload.source_topic_id} 不存在",
        )

    target_topic = db.get(TopicBriefing, payload.target_topic_id)
    if target_topic is None:
        raise HTTPException(
            status_code=404,
            detail=f"目标话题 #{payload.target_topic_id} 不存在",
        )

    source_links = list(
        db.scalars(
            select(TopicMaterialLink).where(TopicMaterialLink.topic_id == source_topic.id)
        ).all()
    )
    target_links = list(
        db.scalars(
            select(TopicMaterialLink).where(TopicMaterialLink.topic_id == target_topic.id)
        ).all()
    )

    existing_target_material_ids = {link.material_id for link in target_links}
    now = utcnow()
    for link in source_links:
        if link.material_id in existing_target_material_ids:
            db.delete(link)
        else:
            link.topic_id = target_topic.id
            existing_target_material_ids.add(link.material_id)

    merged_ids: list[int] = list(target_topic.merged_from_ids or [])
    for mid in [source_topic.id, *(source_topic.merged_from_ids or [])]:
        if mid not in merged_ids and mid != target_topic.id:
            merged_ids.append(mid)

    target_topic.merged_from_ids = merged_ids
    target_topic.source_count = max(1, len(existing_target_material_ids))
    target_topic.heat_score = min(100, max(target_topic.heat_score, source_topic.heat_score) + 5)

    if payload.merged_title and payload.merged_title.strip():
        target_topic.title = payload.merged_title.strip()
    if payload.merged_summary and payload.merged_summary.strip():
        target_topic.one_line_summary = payload.merged_summary.strip()

    target_topic.updated_at = now
    source_topic.status = TopicStatus.IGNORED.value
    source_topic.updated_at = now

    db.commit()
    db.refresh(target_topic)
    return _enrich_topics(db, [target_topic])[0]
