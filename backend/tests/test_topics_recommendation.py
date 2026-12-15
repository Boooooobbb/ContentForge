"""Pure sync unit tests for multi-dimensional topic recommendation (Module 2)."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest
from fastapi import HTTPException
from sample_data import seed_database
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base
from app.core.models import Article, Template, TopicBriefing, today_str, utcnow
from app.core.responses import ArticleStatus, SelfRating
from app.modules.topics import router as topics_router
from app.modules.topics import service


@pytest.fixture()
def db_session() -> Generator[Session, None, None]:
    """Yield an isolated, seeded in-memory SQLite Session."""
    engine = create_engine("sqlite:///:memory:", future=True)

    @event.listens_for(engine, "connect")
    def _enable_fks(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = SessionFactory()
    try:
        seed_database(db)
        yield db
    finally:
        db.close()
        engine.dispose()


def test_default_heat_order_and_multidimensional_enrichment(db_session: Session) -> None:
    topics = service.list_topics(db_session)
    assert len(topics) >= 4
    heats = [t["heat_score"] for t in topics]
    assert heats == sorted(heats, reverse=True)

    for item in topics:
        assert 1 <= item["composite_score"] <= 100
        assert item["recommendation_dimension"] in {
            "debate",
            "practical",
            "breaking",
            "deep_value",
            "ip_fit",
        }
        assert item["recommendation_label"]
        assert item["recommendation_reason"]
        dims = item["dimension_scores"]
        assert set(dims.keys()) == {"heat", "timeliness", "relevance", "depth", "track_record"}
        assert all(0 <= v <= 100 for v in dims.values())


def test_sort_lenses_and_diversity_interleaving(db_session: Session) -> None:
    now = utcnow()
    # Add an extra breaking topic so multiple candidates share dimensions
    quick_tpl = db_session.query(Template).filter_by(category="quick_comment").first()
    assert quick_tpl is not None
    extra = TopicBriefing(
        title="快评测试：高频低深度时效热点",
        one_line_summary="刚刚发布的简短更新公告。",
        why_worth_writing="适合 15 分钟快速速评。",
        source_count=1,
        heat_score=78,
        timeliness_score=99,
        relevance_score=72,
        recommended_template_id=quick_tpl.id,
        status="pending",
        is_manual=False,
        merged_from_ids=[],
        briefing_date=today_str(),
        created_at=now,
        updated_at=now,
    )
    db_session.add(extra)
    db_session.commit()

    by_timeliness = service.list_topics(db_session, sort_by="timeliness")
    assert by_timeliness[0]["timeliness_score"] >= by_timeliness[-1]["timeliness_score"]

    by_relevance = service.list_topics(db_session, sort_by="relevance")
    assert [t["relevance_score"] for t in by_relevance] == sorted(
        [t["relevance_score"] for t in by_relevance],
        reverse=True,
    )

    by_depth = service.list_topics(db_session, sort_by="depth")
    assert [t["dimension_scores"]["depth"] for t in by_depth] == sorted(
        [t["dimension_scores"]["depth"] for t in by_depth],
        reverse=True,
    )

    by_balanced = service.list_topics(db_session, sort_by="balanced")
    assert [t["composite_score"] for t in by_balanced] == sorted(
        [t["composite_score"] for t in by_balanced],
        reverse=True,
    )

    by_diversity = service.list_topics(db_session, sort_by="diversity")
    top3_dims = [t["recommendation_dimension"] for t in by_diversity[:3]]
    assert len(set(top3_dims)) >= 3

    # Router parameter forwarding works cleanly
    router_res = topics_router.list_topics(db=db_session, sort_by="balanced")
    assert router_res["code"] == 0
    assert len(router_res["data"]) == len(by_balanced)

    with pytest.raises(HTTPException) as exc_info:
        service.list_topics(db_session, sort_by="unknown_sort")
    assert exc_info.value.status_code == 400


def test_template_track_record_boosts_composite_score(db_session: Session) -> None:
    review_tpl = db_session.query(Template).filter_by(category="tool_review").first()
    clash_tpl = db_session.query(Template).filter_by(category="opinion_clash").first()
    assert review_tpl is not None and clash_tpl is not None

    before_map = {t["id"]: t for t in service.list_topics(db_session)}
    target_topic = next(t for t in before_map.values() if t["recommended_template_id"] == review_tpl.id)

    now = utcnow()
    for idx in range(3):
        db_session.add(
            Article(
                topic_id=target_topic["id"],
                template_id=review_tpl.id,
                title=f"工具实测高赞文章 #{idx}",
                status=ArticleStatus.PUBLISHED.value,
                publish_url=f"https://mp.weixin.qq.com/s/test-good-{idx}",
                self_rating=SelfRating.GOOD.value,
                created_at=now,
                updated_at=now,
            )
        )
    db_session.commit()

    after_map = {t["id"]: t for t in service.list_topics(db_session)}
    updated_topic = after_map[target_topic["id"]]
    assert updated_topic["dimension_scores"]["track_record"] > target_topic["dimension_scores"]["track_record"]
    assert updated_topic["composite_score"] >= target_topic["composite_score"]
