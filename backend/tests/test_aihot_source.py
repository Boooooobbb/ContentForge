from __future__ import annotations

import asyncio
import gzip
from collections.abc import Generator
from typing import Any

import httpx
import pytest
from sample_data import seed_database
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.database import Base
from app.core.models import RuntimeKV, Source
from app.core.seed import (
    AIHOT_HOT_URL,
    AIHOT_MIGRATION_KV_KEY,
    AIHOT_SOURCE_URL,
    ensure_aihot_ranking,
    ensure_builtin_sources,
)
from app.modules.sources import web_extractor


@pytest.fixture()
def empty_db() -> Generator[Session, None, None]:
    engine = create_engine("sqlite:///:memory:", future=True)
    Base.metadata.create_all(bind=engine)
    factory = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    db = factory()
    try:
        yield db
    finally:
        db.close()
        engine.dispose()


def test_seed_database_creates_aihot_as_sixth_source(empty_db: Session) -> None:
    assert seed_database(empty_db) is True

    sources = empty_db.query(Source).order_by(Source.id).all()
    assert len(sources) == 6
    assert [source.id for source in sources[:5]] == [1, 2, 3, 4, 5]

    aihot = sources[5]
    assert aihot.id == 6
    assert aihot.name == "AIHOT · 数字生命卡兹克 AI 精选"
    assert aihot.source_type == "rss"
    assert aihot.url == AIHOT_SOURCE_URL


def test_ensure_builtin_sources_backfills_once_and_respects_deletion(empty_db: Session) -> None:
    seed_database(empty_db)
    empty_db.query(Source).filter(Source.url == AIHOT_SOURCE_URL).delete()
    empty_db.commit()

    assert ensure_builtin_sources(empty_db) is True
    assert empty_db.query(Source).filter(Source.url == AIHOT_SOURCE_URL).count() == 1
    marker = empty_db.get(RuntimeKV, AIHOT_MIGRATION_KV_KEY)
    assert marker is not None
    assert marker.value == {"migrated": True, "url": AIHOT_SOURCE_URL}

    assert ensure_builtin_sources(empty_db) is False
    assert empty_db.query(Source).filter(Source.url == AIHOT_SOURCE_URL).count() == 1

    empty_db.query(Source).filter(Source.url == AIHOT_SOURCE_URL).delete()
    empty_db.commit()
    assert ensure_builtin_sources(empty_db) is False
    assert empty_db.query(Source).filter(Source.url == AIHOT_SOURCE_URL).count() == 0


def test_aihot_compressed_rss_is_requested_and_parsed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>AIHOT · 数字生命卡兹克 AI 精选</title>
        <item>
          <title>今日 AI 精选：模型、产品与论文</title>
          <link>https://aihot.news/p/2026-12-11</link>
          <description><![CDATA[覆盖模型发布、AI 产品与最新论文。]]></description>
          <pubDate>Fri, 11 Dec 2026 08:00:00 GMT</pubDate>
        </item>
      </channel>
    </rss>"""
    seen_headers: dict[str, str] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen_headers.update(request.headers)
        return httpx.Response(
            200,
            headers={
                "content-type": "application/rss+xml; charset=utf-8",
                "content-encoding": "gzip",
            },
            content=gzip.compress(rss_xml.encode("utf-8")),
            request=request,
        )

    transport = httpx.MockTransport(handler)
    async_client = httpx.AsyncClient
    monkeypatch.setattr(
        web_extractor.httpx,
        "AsyncClient",
        lambda **kwargs: async_client(transport=transport, **kwargs),
    )
    monkeypatch.setattr(
        web_extractor.socket,
        "getaddrinfo",
        lambda *_args, **_kwargs: [(2, 1, 6, "", ("93.184.216.34", 443))],
    )

    result: dict[str, Any] = asyncio.run(web_extractor.test_rss_feed(AIHOT_SOURCE_URL))

    assert "gzip" in seen_headers["accept-encoding"].lower()
    assert result["reachable"] is True
    assert result["feed_format"] == "rss"
    assert result["feed_title"] == "AIHOT · 数字生命卡兹克 AI 精选"
    assert result["item_count"] == 1
    assert result["sample_items"][0]["title"] == "今日 AI 精选：模型、产品与论文"


def test_new_workspace_has_no_sample_content(
    monkeypatch: pytest.MonkeyPatch, empty_db: Session
) -> None:
    from sqlalchemy.orm import sessionmaker

    from app.core import database
    from app.core.models import Article, Material, Template, TopicBriefing

    engine = empty_db.get_bind()
    monkeypatch.setattr(database, "engine", engine)
    monkeypatch.setattr(database, "SessionLocal", sessionmaker(bind=engine))
    monkeypatch.setattr(database, "_initialized", False)
    database.ensure_initialized()
    assert {s.url for s in empty_db.query(Source)} == {AIHOT_SOURCE_URL, AIHOT_HOT_URL}
    assert empty_db.query(Template).count() == 4
    for model in (Article, Material, TopicBriefing):
        assert empty_db.query(model).count() == 0


def test_ranking_ingest_and_reorder(empty_db: Session, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.core.models import Material
    from app.modules.sources import aihot, service

    ensure_aihot_ranking(empty_db)
    ensure_aihot_ranking(empty_db)
    source = empty_db.query(Source).one()
    assert source.url == AIHOT_HOT_URL
    source_id = source.id
    monkeypatch.setattr(service.state_store, "record_source_fetch_result", lambda **kw: None)
    db = empty_db
    existing = Material(title="原始 RSS", content="原文", url="https://aihot.news/items/abc")
    db.add(existing)
    db.commit()
    first = """# AIHOT 当前热点 Top 2
第 1 名：[标题一](https://aihot.news/items/abc)
   信源：A、B（2 个）· 最新进展 12-15 10:30
第 2 名：[标题二](https://aihot.news/items/xyz)
   信源：C（1 个）· 最新进展 12-15 10:20
"""

    def ingest(text: str) -> dict[str, Any]:
        return service._ingest_source_fetch_result(
            db,
            source,
            raw_items=aihot.parse_hot(text),
            fetch_mode="live",
            error_message=None,
            http_meta={},
            duration_ms=2,
            scope="single",
        )

    assert ingest(first)["inserted_count"] == 1
    rows = service.list_materials(db, source_id=source_id, include_content=False)
    assert [row["aihot"]["rank"] for row in rows] == [1, 2]
    assert rows[0]["id"] == existing.id
    assert rows[0]["aihot"]["source_count"] == 2
    assert existing.content == "原文"
    assert (
        ingest(first.replace("abc", "tmp").replace("xyz", "abc").replace("tmp", "xyz"))[
            "inserted_count"
        ]
        == 0
    )
    assert service.get_material(db, existing.id)["aihot"]["rank"] == 2
    assert db.query(Material).count() == 2
    with pytest.raises(ValueError):
        ingest(first.replace("Top 2", "Top 10"))
    with pytest.raises(ValueError):
        ingest(first.replace("https://aihot.news", "https://example.com"))
    assert service.get_material(db, existing.id)["aihot"]["rank"] == 2

    async def response(url: str, **kwargs: Any) -> tuple:
        assert url == AIHOT_HOT_URL
        assert "aihot-skill" in kwargs["user_agent"]
        return url, "text/markdown", first, {}

    monkeypatch.setattr(aihot, "_safe_http_get", response)
    preview = asyncio.run(service.test_feed_endpoint(AIHOT_HOT_URL))
    assert preview["reachable"] and preview["item_count"] == 2
    db.delete(source)
    db.commit()
    ensure_aihot_ranking(db)
    assert db.query(Source).count() == 0
