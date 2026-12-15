"""Business logic for Module 5: Articles (稿件进度、发布回填与轻量周度复盘)."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, defer

from app.core import writing_memory
from app.core.models import (
    Article,
    DraftSnapshot,
    FinalSnapshot,
    RuntimeKV,
    Template,
    TopicBriefing,
    utcnow,
)
from app.core.responses import ArticleStatus, SelfRating, TopicStatus
from app.modules.articles.schemas import ArticlePublishRequest

DEFAULT_WEEKLY_TARGET = 5
WEEKLY_TARGET = DEFAULT_WEEKLY_TARGET
MIN_WEEKLY_TARGET = 1
MAX_WEEKLY_TARGET = 50
EDITORIAL_SETTINGS_KV_KEY = "editorial_settings"


def _count_published_articles(db: Session) -> int:
    count = (
        db.scalar(
            select(func.count(Article.id)).where(Article.status == ArticleStatus.PUBLISHED.value)
        )
        or 0
    )
    return int(count)


def get_weekly_target(db: Session) -> int:
    """Read user-configured weekly target from durable RuntimeKV, defaulting cleanly to 5."""
    row = db.get(RuntimeKV, EDITORIAL_SETTINGS_KV_KEY)
    if row is None or not isinstance(row.value, dict):
        return DEFAULT_WEEKLY_TARGET

    raw = row.value.get("weekly_target")
    if isinstance(raw, bool):
        return DEFAULT_WEEKLY_TARGET

    try:
        parsed = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return DEFAULT_WEEKLY_TARGET

    if MIN_WEEKLY_TARGET <= parsed <= MAX_WEEKLY_TARGET:
        return parsed
    return DEFAULT_WEEKLY_TARGET


def get_weekly_target_info(db: Session) -> dict[str, int]:
    """Return current weekly publishing target, published count, and allowed bounds."""
    return {
        "weekly_target": get_weekly_target(db),
        "published_count": _count_published_articles(db),
        "min": MIN_WEEKLY_TARGET,
        "max": MAX_WEEKLY_TARGET,
    }


def set_weekly_target(db: Session, target: int) -> dict[str, int]:
    """Persist user-configured weekly publishing target in durable RuntimeKV."""
    if (
        isinstance(target, bool)
        or not isinstance(target, int)
        or not (MIN_WEEKLY_TARGET <= target <= MAX_WEEKLY_TARGET)
    ):
        raise HTTPException(
            status_code=400,
            detail=f"每周目标必须为 {MIN_WEEKLY_TARGET} 至 {MAX_WEEKLY_TARGET} 之间的整数",
        )

    now = utcnow()
    row = db.get(RuntimeKV, EDITORIAL_SETTINGS_KV_KEY)
    if row is None:
        try:
            db.add(
                RuntimeKV(
                    key=EDITORIAL_SETTINGS_KV_KEY,
                    value={"weekly_target": target},
                    updated_at=now,
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            row = db.get(RuntimeKV, EDITORIAL_SETTINGS_KV_KEY)
            if row is not None:
                next_value = dict(row.value) if isinstance(row.value, dict) else {}
                next_value["weekly_target"] = target
                row.value = next_value
                row.updated_at = now
                db.commit()
    else:
        next_value = dict(row.value) if isinstance(row.value, dict) else {}
        next_value["weekly_target"] = target
        row.value = next_value
        row.updated_at = now
        db.commit()

    return get_weekly_target_info(db)


def _enrich_articles_with_templates(
    db: Session,
    articles: list[Article],
    *,
    include_content: bool = True,
) -> tuple[list[dict[str, Any]], dict[int, Template]]:
    if not articles:
        return [], {}

    topic_ids = {a.topic_id for a in articles if a.topic_id is not None}
    template_ids = {a.template_id for a in articles if a.template_id is not None}

    topic_title_map: dict[int, str] = {}
    if topic_ids:
        topic_rows = db.execute(
            select(TopicBriefing.id, TopicBriefing.title).where(TopicBriefing.id.in_(topic_ids))
        ).all()
        topic_title_map = {int(tid): title for tid, title in topic_rows}

    template_map: dict[int, Template] = {}
    if template_ids:
        templates = db.scalars(select(Template).where(Template.id.in_(template_ids))).all()
        template_map = {tpl.id: tpl for tpl in templates}

    enriched: list[dict[str, Any]] = []
    for article in articles:
        tpl = template_map.get(article.template_id) if article.template_id else None
        enriched.append(
            {
                "id": article.id,
                "topic_id": article.topic_id,
                "template_id": article.template_id,
                "topic_title": topic_title_map.get(article.topic_id) if article.topic_id else None,
                "template_name": tpl.name if tpl else None,
                "template_category": tpl.category if tpl else None,
                "title": article.title,
                "title_options": list(article.title_options or []) if include_content else [],
                "outline": list(article.outline or []) if include_content else [],
                "content_markdown": article.content_markdown if include_content else "",
                "citations": list(article.citations or []) if include_content else [],
                "personal_viewpoint": article.personal_viewpoint,
                "status": article.status,
                "publish_url": article.publish_url,
                "self_rating": article.self_rating,
                "review_note": article.review_note,
                "generation_count": article.generation_count,
                "created_at": article.created_at.isoformat() if article.created_at else None,
                "updated_at": article.updated_at.isoformat() if article.updated_at else None,
            }
        )
    return enriched, template_map


def _enrich_articles(
    db: Session,
    articles: list[Article],
    *,
    include_content: bool = True,
) -> list[dict[str, Any]]:
    items, _ = _enrich_articles_with_templates(db, articles, include_content=include_content)
    return items


def _apply_article_content_defer(stmt: Any, include_content: bool) -> Any:
    if include_content:
        return stmt
    return stmt.options(
        defer(Article.title_options),
        defer(Article.outline),
        defer(Article.content_markdown),
        defer(Article.citations),
    )


def list_articles(
    db: Session,
    status: str | None = None,
    template_id: int | None = None,
    include_content: bool = True,
    limit: int | None = None,
) -> dict[str, Any]:
    stmt = _apply_article_content_defer(select(Article), include_content)
    has_status_filter = bool(status and status.strip() and status.strip().lower() != "all")
    if has_status_filter and status is not None:
        status_val = status.strip()
        if status_val not in {s.value for s in ArticleStatus}:
            raise HTTPException(status_code=400, detail=f"无效的稿件状态: {status_val}")
        stmt = stmt.where(Article.status == status_val)

    if template_id is not None:
        stmt = stmt.where(Article.template_id == template_id)

    stmt = stmt.order_by(Article.updated_at.desc(), Article.id.desc())
    if limit is not None:
        stmt = stmt.limit(limit)

    rows = list(db.scalars(stmt).all())
    items = _enrich_articles(db, rows, include_content=include_content)

    if not has_status_filter and template_id is None and limit is None:
        published_count = sum(1 for row in rows if row.status == ArticleStatus.PUBLISHED.value)
    else:
        published_count = _count_published_articles(db)

    return {
        "items": items,
        "meta": {
            "total": len(items),
            "published_count": published_count,
            "weekly_target": get_weekly_target(db),
        },
    }


def get_article(db: Session, article_id: int) -> dict[str, Any]:
    article = db.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")
    return _enrich_articles(db, [article])[0]


def delete_article(db: Session, article_id: int, expected_updated_at: str) -> dict[str, Any]:
    article = db.get(Article, article_id, with_for_update=True)
    if article is None:
        raise HTTPException(status_code=404, detail="稿件已删除或不存在")
    if article.updated_at.isoformat() != expected_updated_at:
        raise HTTPException(status_code=409, detail="稿件已更新，请刷新列表后重新确认删除。")

    topic_id = article.topic_id
    topic = db.get(TopicBriefing, topic_id, with_for_update=True) if topic_id else None
    keys = [f"studio_{kind}:{article_id}" for kind in ("variants", "annotations", "images")]
    db.execute(delete(RuntimeKV).where(RuntimeKV.key.in_(keys)))
    for model in (DraftSnapshot, FinalSnapshot):
        db.execute(delete(model).where(model.article_id == article_id))
    db.execute(
        update(Template).where(Template.source_article_id == article_id).values(source_article_id=None)
    )
    db.delete(article)
    db.flush()
    if topic and topic.status == TopicStatus.DRAFTED.value:
        remaining = db.scalar(select(Article.id).where(Article.topic_id == topic.id).limit(1))
        if remaining is None:
            topic.status = TopicStatus.PENDING.value
    db.commit()
    return {"deleted": True, "id": article_id}


def get_weekly_review(db: Session, *, include_content: bool = True) -> list[dict[str, Any]]:
    """Lightweight weekly review grouped by template (strictly no heavy analytics dashboard)."""
    stmt = _apply_article_content_defer(
        select(Article)
        .where(Article.status == ArticleStatus.PUBLISHED.value)
        .order_by(Article.updated_at.desc(), Article.id.desc()),
        include_content,
    )
    published_rows = list(db.scalars(stmt).all())
    enriched_published, template_map = _enrich_articles_with_templates(
        db, published_rows, include_content=include_content
    )

    grouped: dict[int | None, list[dict[str, Any]]] = {}
    for art in enriched_published:
        grouped.setdefault(art["template_id"], []).append(art)

    groups: list[dict[str, Any]] = []
    for tpl_id, group_articles in grouped.items():
        tpl = template_map.get(tpl_id) if tpl_id is not None else None
        good_count = sum(1 for a in group_articles if a.get("self_rating") == SelfRating.GOOD.value)
        avg_count = sum(
            1 for a in group_articles if a.get("self_rating") == SelfRating.AVERAGE.value
        )
        poor_count = sum(1 for a in group_articles if a.get("self_rating") == SelfRating.POOR.value)

        groups.append(
            {
                "template_id": tpl_id,
                "template_name": tpl.name if tpl else "未绑定模板",
                "template_category": tpl.category if tpl else None,
                "template_status": tpl.status if tpl else None,
                "articles": group_articles,
                "rating_summary": {
                    "good": good_count,
                    "average": avg_count,
                    "poor": poor_count,
                },
            }
        )

    groups.sort(
        key=lambda g: (
            -len(g["articles"]),
            g["template_id"] if g["template_id"] is not None else 10**9,
        )
    )
    return groups


def publish_and_review_article(
    db: Session,
    article_id: int,
    payload: ArticlePublishRequest,
) -> dict[str, Any]:
    article = db.get(Article, article_id, with_for_update=True)
    if article is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")

    if payload.expected_updated_at and article.updated_at.isoformat() != payload.expected_updated_at:
        raise HTTPException(status_code=409, detail="稿件已变化，请重新打开发布与复盘后确认终稿")
    next_status = payload.status.value if payload.status is not None else article.status
    next_url = (
        payload.publish_url
        if payload.publish_url is not None
        else (article.publish_url or "").strip()
    )

    if next_status == ArticleStatus.PUBLISHED.value and not next_url:
        raise HTTPException(
            status_code=400,
            detail="状态切换为「已发」时，必须回填公众号正式发布链接",
        )

    if payload.status is not None:
        article.status = next_status
    if payload.publish_url is not None:
        article.publish_url = next_url
    if "self_rating" in payload.model_fields_set:
        article.self_rating = (
            payload.self_rating.value if payload.self_rating is not None else None
        )
    if payload.review_note is not None:
        article.review_note = payload.review_note

    report = None
    if next_status == ArticleStatus.PUBLISHED.value:
        report = writing_memory.publication(db, article, payload)
    article.updated_at = utcnow()
    db.commit()
    db.refresh(article)
    result = _enrich_articles(db, [article])[0]
    if report is not None:
        result["writing_report"] = report
    return result
