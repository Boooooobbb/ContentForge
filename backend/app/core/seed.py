"""Idempotent initial database seeder aligned with ContentForge product workflow."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.models import (
    RuntimeKV,
    Source,
    Template,
)
from app.core.responses import (
    SourceType,
)

AIHOT_HOT_URL = "https://aihot.news/api/v1/agent/hot"
AIHOT_SOURCE_URL = "https://aihot.news/feed/full.xml"
AIHOT_MIGRATION_KV_KEY = "builtin_source_migrated:aihot_news_v1"
DECONSTRUCT_PRESETS_MIGRATION_KV_KEY = "builtin_templates_migrated:deconstruct_presets_v1"


def _new_aihot_source(*, ip_topic: str) -> Source:
    return Source(
        name="AIHOT · 数字生命卡兹克 AI 精选",
        source_type=SourceType.RSS.value,
        url=AIHOT_SOURCE_URL,
        fetch_interval_minutes=180,
        tags=["AI", "大模型", "快讯", "产品", "精选"],
        ip_topic=ip_topic,
        weight=9,
        is_active=True,
        last_fetched_at=None,
    )


def ensure_builtin_sources(db: Session) -> bool:
    """Backfill newly introduced built-in sources once without resurrecting deletions."""
    if db.get(RuntimeKV, AIHOT_MIGRATION_KV_KEY) is not None:
        return False

    existing = (
        db.query(Source)
        .filter(func.lower(Source.url).contains("aihot.news/feed/"))
        .first()
    )
    inserted = existing is None
    if inserted:
        db.add(_new_aihot_source(ip_topic=settings.DEFAULT_IP_NAME))

    db.add(
        RuntimeKV(
            key=AIHOT_MIGRATION_KV_KEY,
            value={"migrated": True, "url": AIHOT_SOURCE_URL},
        )
    )
    try:
        db.commit()
    except IntegrityError:
        # Another startup may have completed the same migration concurrently.
        db.rollback()
        return False
    return inserted


def ensure_aihot_ranking(db: Session) -> None:
    key = "builtin_source_migrated:aihot_top_v1"
    if db.get(RuntimeKV, key) is not None:
        return
    if not db.query(Source).filter(Source.url == AIHOT_HOT_URL).first():
        db.add(Source(
            name="AIHOT · 热点榜 Top 10", source_type=SourceType.RSS.value,
            url=AIHOT_HOT_URL, fetch_interval_minutes=60, tags=["AI", "热点榜"],
            ip_topic=settings.DEFAULT_IP_NAME, weight=10, is_active=True,
        ))
    db.add(RuntimeKV(key=key, value={"migrated": True}))
    try:
        db.commit()
    except IntegrityError:
        db.rollback()


def seed_deconstruct_preset_templates(
    db: Session, *, respect_migration_flag: bool = False
) -> dict[str, Any]:
    """Idempotently seed the 4 genre deconstruction presets without resurrecting user deletions."""
    from app.modules.templates.deconstructor import build_builtin_deconstruct_presets

    if respect_migration_flag and db.get(RuntimeKV, DECONSTRUCT_PRESETS_MIGRATION_KV_KEY) is not None:
        return {"inserted_count": 0, "skipped_count": 4, "inserted": []}

    presets = build_builtin_deconstruct_presets()
    existing_names = {str(row[0]) for row in db.query(Template.name).all()}

    now = datetime.now(UTC)
    inserted_models: list[Template] = []
    skipped_count = 0

    for preset in presets:
        if preset["name"] in existing_names:
            skipped_count += 1
            continue
        tpl = Template(
            name=preset["name"],
            category=preset["category"],
            target_ip=preset["target_ip"],
            status=preset["status"],
            title_formulas=preset["title_formulas"],
            opening_hook=preset["opening_hook"],
            argument_slots=preset["argument_slots"],
            case_citation_rules=preset["case_citation_rules"],
            ending_action=preset["ending_action"],
            tone_style=preset["tone_style"],
            forbidden_words=preset["forbidden_words"],
            case_preferences=preset["case_preferences"],
            extraction_rationale=preset["extraction_rationale"],
            source_article_id=None,
            created_at=now,
            updated_at=now,
        )
        db.add(tpl)
        inserted_models.append(tpl)

    kv_row = db.get(RuntimeKV, DECONSTRUCT_PRESETS_MIGRATION_KV_KEY)
    if kv_row is None:
        db.add(
            RuntimeKV(
                key=DECONSTRUCT_PRESETS_MIGRATION_KV_KEY,
                value={"migrated": True, "preset_names": [p["name"] for p in presets]},
            )
        )

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        return {"inserted_count": 0, "skipped_count": len(presets), "inserted": []}

    for tpl in inserted_models:
        db.refresh(tpl)

    return {
        "inserted_count": len(inserted_models),
        "skipped_count": skipped_count,
        "inserted": inserted_models,
    }


def ensure_builtin_preset_templates(db: Session) -> bool:
    """Backfill the 4 deconstruct genre preset templates once on existing databases."""
    result = seed_deconstruct_preset_templates(db, respect_migration_flag=True)
    return int(result["inserted_count"]) > 0
