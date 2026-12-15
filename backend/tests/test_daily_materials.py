from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.core import models
from app.core.database import Base
from app.core.material_retention import MARKER, clean_materials
from app.core.models import (
    Article,
    DraftSnapshot,
    Material,
    RuntimeKV,
    Source,
    TopicBriefing,
    TopicMaterialLink,
)
from app.modules.sources import service


def test_beijing_rollover_preserves_references_and_blocks_feed_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    midnight = datetime(2026, 12, 15, 16, tzinfo=UTC)
    old = midnight - timedelta(microseconds=1)
    assert models.today_str(old) == "2026-12-15"
    assert models.today_str(midnight) == "2026-12-16"
    assert models.pool_start(midnight) == midnight
    monkeypatch.setattr(models, "utcnow", lambda: midnight)
    monkeypatch.setattr(service, "_utcnow", lambda: midnight)
    monkeypatch.setattr(service.state_store, "record_source_fetch_result", lambda **kwargs: None)
    monkeypatch.setattr(
        service.state_store, "load_state", lambda **kwargs: {"source_health": {}, "fetch_history": []}
    )
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        db.add(Source(id=1, name="AI", source_type="rss"))
        db.add(TopicBriefing(id=1, title="test"))
        db.add_all(
            Material(
                id=i,
                title=f"news {i}",
                url=f"https://example.org/{i}",
                fetched_at=old if i < 8 else midnight,
                source_id=1,
                is_manual=i == 7,
            )
            for i in range(1, 9)
        )
        db.add(TopicMaterialLink(topic_id=1, material_id=1))
        db.add(
            Article(
                id=1,
                title="draft",
                citations=[{"material_id": 2}, {"url": "https://example.org/5"}],
            )
        )
        db.add(
            RuntimeKV(
                key="studio_variants:1", value={"items": [{"citations": [{"material_id": "3"}]}]}
            )
        )
        db.add(
            DraftSnapshot(
                article_id=1, generation=1, originals={"a": {"material_ids": [4]}}, scope="test"
            )
        )
        db.commit()
        assert clean_materials(db, old) == 0
        assert clean_materials(db, midnight) == 2
        assert clean_materials(db, midnight) == 0
        assert set(db.scalars(select(Material.id))) == {1, 2, 3, 4, 5, 8}
        assert db.get_one(RuntimeKV, MARKER).value["deleted"] == 2
        assert [m["id"] for m in service.list_materials(db, include_content=False)] == [8]
        assert [m["id"] for m in service.list_materials(db, hours=168, q="news")] == [8]
        assert service.list_sources(db)[0]["material_count"] == 1
        summary = service.get_health_summary(db)
        assert summary["total_materials"] == 1
        assert summary["cleanup_day"] == summary["pool_day"] == "2026-12-16"
        assert summary["expired_deleted"] == 2
        result = service._ingest_source_fetch_result(
            db,
            db.get_one(Source, 1),
            raw_items=[
                {"url": "https://example.org/6", "title": "undated"},
                {"title": "yesterday", "published_at": old},
                {"title": "brand new", "published_at": midnight},
            ],
            fetch_mode="live",
            error_message=None,
            http_meta={},
            duration_ms=0,
            scope="all",
        )
        assert result["inserted_count"] == 1
        assert {m["title"] for m in service.list_materials(db)} == {"news 8", "brand new"}
        db.commit()
        assert clean_materials(db, midnight + timedelta(days=1)) == 2
        assert set(db.scalars(select(Material.id))) == {1, 2, 3, 4, 5}
