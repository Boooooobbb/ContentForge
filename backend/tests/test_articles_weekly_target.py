"""Pure sync unit tests for configurable weekly publishing target (Module 5)."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sample_data import seed_database
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base
from app.core.models import RuntimeKV
from app.main import app
from app.modules.articles import router as articles_router
from app.modules.articles import service
from app.modules.articles.schemas import WeeklyTargetUpdate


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


def test_default_weekly_target_is_five(db_session: Session) -> None:
    assert service.get_weekly_target(db_session) == 5

    listing = service.list_articles(db_session)
    assert listing["meta"]["weekly_target"] == 5

    info = service.get_weekly_target_info(db_session)
    assert info["weekly_target"] == 5
    assert info["min"] == 1
    assert info["max"] == 50
    assert info["published_count"] == listing["meta"]["published_count"]


def test_set_weekly_target_persists_and_preserves_sibling_keys(db_session: Session) -> None:
    db_session.add(
        RuntimeKV(
            key=service.EDITORIAL_SETTINGS_KV_KEY,
            value={"other_pref": "keep-me", "weekly_target": 5},
        )
    )
    db_session.commit()

    updated = service.set_weekly_target(db_session, 8)
    assert updated["weekly_target"] == 8

    # Verify DB row persisted & kept sibling key intact
    db_session.expire_all()
    row = db_session.get(RuntimeKV, service.EDITORIAL_SETTINGS_KV_KEY)
    assert row is not None
    assert row.value == {"other_pref": "keep-me", "weekly_target": 8}

    assert service.get_weekly_target(db_session) == 8
    assert service.list_articles(db_session)["meta"]["weekly_target"] == 8


def test_weekly_target_boundaries_and_validation(db_session: Session) -> None:
    assert service.set_weekly_target(db_session, 1)["weekly_target"] == 1
    assert service.set_weekly_target(db_session, 50)["weekly_target"] == 50

    for bad_val in (0, -1, 51, True):
        with pytest.raises(ValidationError):
            WeeklyTargetUpdate(weekly_target=bad_val)
        with pytest.raises(HTTPException) as exc_info:
            service.set_weekly_target(db_session, bad_val)
        assert exc_info.value.status_code == 400


def test_malformed_runtime_kv_falls_back_to_default(db_session: Session) -> None:
    db_session.add(
        RuntimeKV(
            key=service.EDITORIAL_SETTINGS_KV_KEY,
            value={"weekly_target": "oops"},
        )
    )
    db_session.commit()
    assert service.get_weekly_target(db_session) == 5

    row = db_session.get(RuntimeKV, service.EDITORIAL_SETTINGS_KV_KEY)
    assert row is not None
    row.value = {"weekly_target": True}
    db_session.commit()
    assert service.get_weekly_target(db_session) == 5

    row.value = {"weekly_target": 999}
    db_session.commit()
    assert service.get_weekly_target(db_session) == 5


def test_router_handlers_and_route_ordering(db_session: Session) -> None:
    initial_resp = articles_router.get_weekly_target(db=db_session)
    assert initial_resp["code"] == 0
    assert initial_resp["message"] == "ok"
    assert initial_resp["data"]["weekly_target"] == 5
    assert initial_resp["data"]["min"] == 1
    assert initial_resp["data"]["max"] == 50

    update_resp = articles_router.update_weekly_target(
        payload=WeeklyTargetUpdate(weekly_target=7),
        db=db_session,
    )
    assert update_resp["code"] == 0
    assert update_resp["data"]["weekly_target"] == 7

    # Ensure static /weekly-target routes precede /{article_id} so FastAPI never shadows them
    route_paths = [getattr(r, "path", "") for r in articles_router.router.routes]
    assert "/weekly-target" in route_paths
    assert "/{article_id}" in route_paths
    assert route_paths.index("/weekly-target") < route_paths.index("/{article_id}")

    openapi_paths = app.openapi()["paths"]
    assert "/api/v1/articles/weekly-target" in openapi_paths
    assert "get" in openapi_paths["/api/v1/articles/weekly-target"]
    assert "put" in openapi_paths["/api/v1/articles/weekly-target"]
    assert "/api/v1/articles/{article_id}" in openapi_paths
