"""Pytest fixtures providing an isolated seeded SQLite test database."""

from __future__ import annotations

from collections.abc import Generator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sample_data import seed_database
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base, get_db
from app.core.models import RuntimeKV
from app.core.team_auth import COOKIE, _session_key, password_hash
from app.main import app

TEST_VERIFIER = password_hash("shared password for tests")


@pytest.fixture()
def client(tmp_path: Path) -> Generator[TestClient, None, None]:
    """Yield a FastAPI TestClient backed by an isolated temporary SQLite database."""
    db_file = tmp_path / "test_contentforge.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )

    @event.listens_for(test_engine, "connect")
    def _enable_sqlite_fks(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    TestingSessionLocal = sessionmaker(
        autocommit=False,
        autoflush=False,
        bind=test_engine,
    )

    Base.metadata.create_all(bind=test_engine)

    # Seed isolated DB once per test
    seed_session = TestingSessionLocal()
    try:
        seed_database(seed_session)
        seed_session.add(RuntimeKV(key=_session_key("test-session"), value={}))
        seed_session.commit()
    finally:
        seed_session.close()

    def override_get_db() -> Generator[Session, None, None]:
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    test_client = TestClient(app)
    test_client.cookies.set(COOKIE, "test-session", domain="testserver.local", path="/api/v1")
    try:
        yield test_client
    finally:
        test_client.close()
        app.dependency_overrides.clear()
        Base.metadata.drop_all(bind=test_engine)
        test_engine.dispose()


@pytest.fixture(autouse=True)
def isolated_services(monkeypatch: pytest.MonkeyPatch) -> None:
    from fake_llm import MockLLMClient

    from app.core.config import settings
    from app.modules.sources import service as sources
    from app.modules.studio import service as studio
    from app.modules.templates import service as templates

    monkeypatch.setattr(settings, "OPENAI_NEXT_API_KEY", SecretStr(""))
    monkeypatch.setattr(settings, "TEAM_USERNAME", "TeamEditor")
    monkeypatch.setattr(settings, "TEAM_PASSWORD_HASH", SecretStr(TEST_VERIFIER))
    for module in (studio, templates):
        monkeypatch.setattr(module, "get_llm_client", MockLLMClient)
    monkeypatch.setattr(studio, "_BUILTIN_DRAFT_METHODS", (*studio._BUILTIN_DRAFT_METHODS, MockLLMClient.generate_draft))
    monkeypatch.setattr(studio, "_BUILTIN_VARIANT_METHODS", (*studio._BUILTIN_VARIANT_METHODS, MockLLMClient.generate_draft_variants))

    fetch = sources._fetch_feed_items

    async def fetch_feed(source, **kwargs):
        if source.url and source.url.startswith("https://fixture.example.org/"):
            items = [
                {"title": title, "url": f"{source.url}/{i}", "summary": title, "content": title,
                 "published_at": sources._utcnow()}
                for i, title in enumerate(["新模型技术评测", "智能办公工作流实践"])
            ]
            return items, "live", None, {}
        return await fetch(source, **kwargs)

    monkeypatch.setattr(sources, "_fetch_feed_items", fetch_feed)
