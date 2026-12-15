"""Comprehensive unit & regression tests for Module 1 (Sources · 信息源管理 / 采集层)."""

from __future__ import annotations

from collections.abc import Coroutine, Generator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from sample_data import seed_database
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import Settings, _normalize_database_url
from app.core.database import Base
from app.core.models import Material, Source, TopicBriefing, TopicMaterialLink, today_str
from app.main import app
from app.modules.sources import router as sources_router_mod
from app.modules.sources import service, state_store, web_extractor
from app.modules.sources.router import router as sources_router
from app.modules.sources.scheduler import (
    SourcesScheduler,
    compute_source_schedule,
    sources_scheduler,
)
from app.modules.sources.schemas import (
    ManualMaterialCreate,
    MaterialUpdate,
    OpmlImportRequest,
    SourceCreate,
)
from app.modules.sources.web_extractor import (
    decode_response_bytes,
    extract_webpage,
    parse_feed_document,
    parse_webpage_html,
    validate_outbound_url,
)
from app.modules.sources.web_extractor import test_rss_feed as probe_rss_feed


def _run_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    """Drive an async coroutine that performs no real network I/O synchronously."""
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("Coroutine unexpectedly suspended for real async I/O")


class _FakeStreamResponse:
    def __init__(
        self,
        *,
        status_code: int = 200,
        headers: dict[str, str] | None = None,
        chunks: list[bytes] | None = None,
    ) -> None:
        self.status_code = status_code
        self.headers = headers or {}
        self.encoding = "utf-8"
        self._chunks = chunks or []
        self.chunks_read = 0

    @property
    def is_redirect(self) -> bool:
        return 300 <= self.status_code < 400 and self.status_code != 304

    def raise_for_status(self) -> None:
        if self.status_code >= 400:
            req = web_extractor.httpx.Request("GET", "https://example.com")
            resp = web_extractor.httpx.Response(self.status_code, request=req)
            raise web_extractor.httpx.HTTPStatusError("HTTP error", request=req, response=resp)

    async def aiter_bytes(self):
        for chunk in self._chunks:
            self.chunks_read += 1
            yield chunk

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


class _FakeAsyncClient:
    def __init__(self, responses: list[_FakeStreamResponse]) -> None:
        self._responses = list(responses)
        self.requested_urls: list[str] = []
        self.sent_headers: list[dict[str, str]] = []

    def stream(self, _method: str, url: str, headers: dict[str, str] | None = None):
        self.requested_urls.append(url)
        self.sent_headers.append(dict(headers or {}))
        return self._responses.pop(0)

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


@pytest.fixture()
def db_session(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[Session, None, None]:
    """Yield an isolated, seeded in-memory SQLite Session with isolated state_store file."""
    state_file = tmp_path / "sources_state.json"
    monkeypatch.setenv("SOURCES_STATE_FILE", str(state_file))
    sources_scheduler.reload_from_store()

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
        sources_scheduler.set_enabled(enabled=False, tick_seconds=300, persist=False)
        db.close()
        engine.dispose()


def test_url_normalization_strips_tracking_params_fragment_and_sorts_query() -> None:
    url_a = (
        "HTTPS://Example.COM/post/123/?b=2&utm_source=wechat&utm_medium=social"
        "&spm=1001&from=timeline&ref=rss&fbclid=abc&gclid=xyz&igshid=1"
        "&chksm=99&scene=27&mpshare=1&srcid=02&a=1#section-2"
    )
    url_b = "https://example.com/post/123?a=1&b=2"

    assert service._normalize_url(url_a) == url_b
    assert service.compute_url_hash(url_a) == service.compute_url_hash(url_b)
    assert service._normalize_url("https://example.com/article/#top") == "https://example.com/article"
    assert service._normalize_url("") == ""


def test_ssrf_guard_and_clash_fake_ip_policy(monkeypatch: pytest.MonkeyPatch) -> None:
    blocked_urls = [
        "",
        "file:///etc/passwd",
        "ftp://example.com/feed.xml",
        "javascript:alert(1)",
        "http://127.0.0.1/rss",
        "http://127.0.0.1:8000/api/v1/health",
        "http://localhost/feed",
        "http://sub.localhost/feed",
        "http://localhost./feed",
        "http://mybox.local/feed",
        "http://10.0.0.5/internal",
        "http://172.16.10.2/internal",
        "http://192.168.1.1/admin",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/rss",
        "http://0.0.0.0/rss",
        # IPv4-mapped IPv6
        "http://[::ffff:127.0.0.1]/rss",
        "http://[::ffff:169.254.169.254]/latest/meta-data/",
        "http://[::ffff:7f00:1]/rss",
        # RFC 6598 CGNAT & Alibaba Cloud IMDS
        "http://100.64.0.1/feed",
        "http://100.100.100.200/latest/meta-data/",
        # Literal Clash Fake-IP MUST STILL BE BLOCKED even when proxy fake-ip is enabled
        "http://198.18.0.48/feed",
        "http://198.19.255.1/feed",
        # Shorthand, decimal, hex, and octal IPv4 literals
        "http://127.1/rss",
        "http://2130706433/rss",
        "http://0x7f000001/rss",
        "http://0177.0.0.1/rss",
    ]
    monkeypatch.setenv("SOURCES_ALLOW_PROXY_FAKE_IP", "true")
    for bad in blocked_urls:
        allowed, reason = validate_outbound_url(bad, resolve_dns=False)
        assert allowed is False, f"Expected SSRF guard to block {bad}"
        assert reason

    # DNS-resolved 198.18.0.48 (Clash TUN Fake-IP) for a valid public domain:
    # allowed when SOURCES_ALLOW_PROXY_FAKE_IP=true, blocked when false
    monkeypatch.setattr(
        web_extractor.socket,
        "getaddrinfo",
        lambda *_a, **_kw: [(2, 1, 6, "", ("198.18.0.48", 443))],
    )
    ok_fake, err_fake = validate_outbound_url("https://sspai.com/feed", resolve_dns=True)
    assert ok_fake is True
    assert err_fake == ""

    monkeypatch.setenv("SOURCES_ALLOW_PROXY_FAKE_IP", "false")
    blocked_fake, err_blocked = validate_outbound_url("https://sspai.com/feed", resolve_dns=True)
    assert blocked_fake is False
    assert "SSRF" in err_blocked

    # DNS-resolved real private/IMDS IPs are ALWAYS blocked even with SOURCES_ALLOW_PROXY_FAKE_IP=true
    monkeypatch.setenv("SOURCES_ALLOW_PROXY_FAKE_IP", "true")
    for evil_ip in ("127.0.0.1", "100.100.100.200", "169.254.169.254", "::ffff:127.0.0.1"):
        monkeypatch.setattr(
            web_extractor.socket,
            "getaddrinfo",
            lambda *_a, _ip=evil_ip, **_kw: [(2, 1, 6, "", (_ip, 443))],
        )
        ok_evil, reason_evil = validate_outbound_url("https://evil.example.com/feed", resolve_dns=True)
        assert ok_evil is False
        assert "SSRF" in reason_evil

    # Async wrappers must return structured errors without raising
    extract_res = _run_coro(extract_webpage("http://127.0.0.1:8000/secret"))
    assert extract_res["success"] is False
    assert "SSRF" in (extract_res["error"] or "")

    feed_res = _run_coro(probe_rss_feed("file:///etc/passwd"))
    assert feed_res["reachable"] is False
    assert feed_res["feed_format"] == "unknown"
    assert feed_res["error"]


def test_redirect_hop_ssrf_blocked_and_streaming_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    for evil_target in (
        "http://127.0.0.1/internal",
        "http://[::ffff:127.0.0.1]/internal",
        "http://100.100.100.200/latest/meta-data/",
        "http://198.18.0.48/internal",
    ):
        fake_client = _FakeAsyncClient(
            [_FakeStreamResponse(status_code=302, headers={"location": evil_target})]
        )
        monkeypatch.setattr(
            web_extractor.httpx,
            "AsyncClient",
            lambda _client=fake_client, **_kw: _client,
        )
        monkeypatch.setattr(web_extractor.socket, "getaddrinfo", lambda *_a, **_kw: [])

        res = _run_coro(extract_webpage("https://public.example.com/start"))
        assert res["success"] is False
        assert "SSRF" in (res["error"] or "")
        assert fake_client.requested_urls == ["https://public.example.com/start"]

    monkeypatch.setattr(web_extractor, "MAX_RESPONSE_BYTES", 32)
    stream_resp = _FakeStreamResponse(
        status_code=200,
        headers={"content-type": "text/plain"},
        chunks=[b"A" * 20, b"B" * 20, b"C" * 20],
    )
    cap_client = _FakeAsyncClient([stream_resp])
    monkeypatch.setattr(web_extractor.httpx, "AsyncClient", lambda **_kw: cap_client)
    monkeypatch.setattr(web_extractor.socket, "getaddrinfo", lambda *_a, **_kw: [])

    final_url, content_type, body, meta = _run_coro(
        web_extractor._safe_http_get("https://public.example.com/big", accept="text/plain")
    )
    assert final_url == "https://public.example.com/big"
    assert content_type == "text/plain"
    assert meta["not_modified"] is False
    assert meta["status_code"] == 200
    assert len(body) == 32
    assert body == ("A" * 20) + ("B" * 12)
    assert stream_resp.chunks_read == 2


def test_resilient_xml_parser_gbk_decode_and_wechat_extractor() -> None:
    # 1. Resilient XML: UTF-8 BOM + leading noise + illegal control char + unescaped '&'
    dirty_rss = (
        "\ufeff   noise before xml\n"
        '<?xml version="1.0" encoding="UTF-8"?>'
        "<rss version='2.0'><channel><title>AI & Agent 周报</title>"
        "<item><title>MCP & 工作流\x0b实战</title>"
        "<link>https://example.org/p1?a=1&b=2</link>"
        "<description>正文含 & 符号测试</description></item>"
        "</channel></rss>"
    )
    parsed = parse_feed_document(dirty_rss)
    assert parsed["feed_format"] == "rss"
    assert parsed["feed_title"] == "AI & Agent 周报"
    assert len(parsed["items"]) == 1
    assert parsed["items"][0]["title"] == "MCP & 工作流实战"
    assert parsed["items"][0]["url"] == "https://example.org/p1?a=1&b=2"

    # 2. GBK/GB18030 smart decode (both XML declared and headerless)
    gbk_xml = '<?xml version="1.0" encoding="gbk"?><rss><channel><title>中文科技源</title></channel></rss>'
    decoded_xml = decode_response_bytes(gbk_xml.encode("gb18030"), "application/xml")
    assert "中文科技源" in decoded_xml

    gbk_html = "<html><body><p>无声明 GBK 中文段落测试</p></body></html>"
    decoded_html = decode_response_bytes(gbk_html.encode("gb18030"), "text/html")
    assert "无声明 GBK 中文段落测试" in decoded_html

    # 3. WeChat Official Account (mp.weixin.qq.com) specialist extractor
    wechat_html = """<!doctype html>
    <html>
      <head>
        <meta property="og:title" content="Fallback OG Title" />
        <script>
          var msg_title = '把 AI 图文线精修压到 25 分钟的底层架构';
          var nickname = htmlDecode("AI 提效实战派");
          var msg_desc = '真实素材溯源 + 固定骨架，彻底告别纯编。';
        </script>
      </head>
      <body>
        <div class="sidebar"><p>无关推荐阅读列表</p></div>
        <div id="js_content">
          <section><p>第一段：为什么越来越多公众号团队放弃自由对话型 Agent？</p></section>
          <img src="https://mmbiz.qpic.cn/demo.png" />
          <br />
          <p>第二段：通过 RSS 定时采集、URL 追踪参数清洗与标题混合相似度去重，信噪比显著提升。</p>
          <section><p>第三段：图片与换行标签之后的段落也必须完整保留。</p></section>
        </div>
        <footer><p>阅读原文 赞赏</p></footer>
      </body>
    </html>"""
    wx = parse_webpage_html(wechat_html, "https://mp.weixin.qq.com/s/demo-article-123")
    assert wx["success"] is True
    assert wx["title"] == "把 AI 图文线精修压到 25 分钟的底层架构"
    assert wx["source_name"] == "AI 提效实战派"
    assert wx["summary"] == "真实素材溯源 + 固定骨架，彻底告别纯编。"
    assert "第一段：为什么越来越多公众号团队放弃自由对话型 Agent" in wx["content"]
    assert "第二段：通过 RSS 定时采集" in wx["content"]
    assert "第三段：图片与换行标签之后的段落也必须完整保留" in wx["content"]
    assert "无关推荐阅读列表" not in wx["content"]
    assert "AI" in wx["suggested_tags"]

    # 4. General blog <article> extraction still works
    blog_html = """<html><head><meta property="og:title" content="普通技术博客" />
    <meta property="og:site_name" content="实战周刊" /></head><body>
    <nav><p>导航栏</p></nav><article><p>这是一篇普通博客的完整正文内容，用于验证常规抓取保持可用。</p></article>
    <footer><p>页脚版权</p></footer></body></html>"""
    blog = parse_webpage_html(blog_html, "https://blog.example.com/post")
    assert blog["success"] is True
    assert blog["title"] == "普通技术博客"
    assert "导航栏" not in blog["content"]


def test_real_fetch_failure_zero_fake_pollution_and_http_304(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    initial_mat_count = db_session.query(Material).count()

    # Create a real https source that will fail with HTTP 503
    real_src = service.create_source(
        db_session,
        SourceCreate(
            name="异常测试真实源",
            source_type="rss",
            url="https://broken-feed.example.com/rss.xml",
            tags=["AI"],
            weight=8,
            is_active=True,
        ),
    )

    fail_client = _FakeAsyncClient([_FakeStreamResponse(status_code=503)])
    monkeypatch.setattr(web_extractor.httpx, "AsyncClient", lambda **_kw: fail_client)
    monkeypatch.setattr(web_extractor.socket, "getaddrinfo", lambda *_a, **_kw: [])

    fail_res = _run_coro(service.fetch_source(db_session, real_src["id"]))
    assert fail_res["fetch_mode"] == "failed"
    assert fail_res["inserted_count"] == 0
    assert fail_res["fetched_count"] == 0
    assert fail_res["materials"] == []
    assert "503" in (fail_res["error_message"] or "")
    # Zero fake materials inserted into SQLite!
    assert db_session.query(Material).count() == initial_mat_count

    # Health state recorded failure and consecutive_failures == 1
    health = state_store.get_source_health(real_src["id"])
    assert health is not None
    assert health["last_status"] == "failed"
    assert health["consecutive_failures"] == 1
    assert health["last_error"]

    # Source list exposes public health view and health-summary counts it as failing
    listed = service.list_sources(db_session, q="异常测试真实源")
    assert listed[0]["health"]["last_status"] == "failed"
    assert listed[0]["health"]["consecutive_failures"] == 1
    summary = service.get_health_summary(db_session)
    assert summary["failing_count"] >= 1
    assert len(summary["recent_runs"]) >= 1

    # Empty-message httpx.ConnectTimeout / ConnectError / generic exception never render empty parens
    for exc_obj, expected_fragment in (
        (web_extractor.httpx.ConnectTimeout(""), "连接或读取超时"),
        (web_extractor.httpx.ConnectError(""), "网络连接失败"),
        (RuntimeError(""), "RuntimeError"),
    ):

        async def _raise_exc(*_a: object, _exc: Exception = exc_obj, **_kw: object) -> Any:
            raise _exc

        monkeypatch.setattr(service, "_safe_http_get", _raise_exc)
        err_res = _run_coro(service.fetch_source(db_session, real_src["id"]))
        assert err_res["fetch_mode"] == "failed"
        assert err_res["inserted_count"] == 0
        assert expected_fragment in (err_res["error_message"] or "")
        assert "（）" not in (err_res["error_message"] or "")

    monkeypatch.setattr(service, "_safe_http_get", web_extractor._safe_http_get)

    # Now simulate live 200 fetch with ETag -> succeeds and resets consecutive_failures to 0
    live_xml = (
        '<?xml version="1.0"?><rss version="2.0"><channel><title>OK</title>'
        "<item><title>真实抓取条目一号</title><link>https://broken-feed.example.com/1</link>"
        "<description>真实内容摘要</description></item></channel></rss>"
    ).encode()
    ok_client = _FakeAsyncClient(
        [
            _FakeStreamResponse(
                status_code=200,
                headers={"content-type": "application/xml", "etag": '"v1-etag"'},
                chunks=[live_xml],
            )
        ]
    )
    monkeypatch.setattr(web_extractor.httpx, "AsyncClient", lambda **_kw: ok_client)
    live_res = _run_coro(service.fetch_source(db_session, real_src["id"]))
    assert live_res["fetch_mode"] == "live"
    assert live_res["inserted_count"] == 1
    assert state_store.get_source_health(real_src["id"])["consecutive_failures"] == 0
    assert state_store.get_source_health(real_src["id"])["etag"] == '"v1-etag"'

    # Next fetch sends If-None-Match and receives HTTP 304 -> not_modified
    not_mod_client = _FakeAsyncClient(
        [_FakeStreamResponse(status_code=304, headers={"etag": '"v1-etag"'})]
    )
    monkeypatch.setattr(web_extractor.httpx, "AsyncClient", lambda **_kw: not_mod_client)
    res_304 = _run_coro(service.fetch_source(db_session, real_src["id"]))
    assert res_304["fetch_mode"] == "not_modified"
    assert res_304["not_modified"] is True
    assert res_304["inserted_count"] == 0
    assert res_304["error_message"] is None
    assert not_mod_client.sent_headers[0].get("If-None-Match") == '"v1-etag"'
    assert state_store.get_source_health(real_src["id"])["last_status"] == "not_modified"


def test_hybrid_chinese_title_dedup_and_url_dedup(db_session: Session) -> None:
    # Prefix stripping + exact match
    assert (
        service.strip_title_prefix("【机器之心】重磅：AI 工作流工程化实践指南")
        == "AI 工作流工程化实践指南"
    )
    # Reordered long Chinese headline: SequenceMatcher alone is ~0.55, bigram Jaccard >= 0.85
    norm_a = service.normalize_title("【机器之心】多智能体工作流工程化实践与本地轻量部署成本优化指南")
    norm_b = service.normalize_title("【量子位】本地轻量部署成本优化指南：多智能体工作流工程化实践")
    assert service.compute_title_similarity(norm_a, norm_b) >= 0.85
    # Short unrelated titles must NOT falsely collide
    assert (
        service.compute_title_similarity(
            service.normalize_title("AI 进展"),
            service.normalize_title("AI 模型"),
        )
        < 0.85
    )

    first = _run_coro(
        service.create_manual_material(
            db_session,
            ManualMaterialCreate(
                title="【机器之心】如何用模板骨皮分离跑通每周五篇公众号更新",
                url="https://example.org/articles/skeleton-guide?id=42",
                content="原创实战正文：先抽骨架再绑本 IP 语气，配合事实溯源大幅减少改稿耗时。",
                tags=["工作流", "实战案例"],
                create_topic_directly=False,
            ),
        )
    )
    assert first["deduplicated"] is False

    # Same canonical URL with tracking params -> url dedup
    dup_url = _run_coro(
        service.create_manual_material(
            db_session,
            ManualMaterialCreate(
                title="完全不同的标题用来验证 URL 去重优先级",
                url="https://EXAMPLE.org/articles/skeleton-guide/?utm_source=mp&scene=27&id=42#top",
                content="另一段正文内容",
                create_topic_directly=False,
            ),
        )
    )
    assert dup_url["deduplicated"] is True
    assert dup_url["dedup_reason"] == "url"
    assert dup_url["dedup_similarity"] is None

    # Different source prefix + same core title -> title_similarity dedup
    dup_prefix = _run_coro(
        service.create_manual_material(
            db_session,
            ManualMaterialCreate(
                title="【36氪】快讯：如何用模板骨皮分离跑通每周五篇公众号更新",
                url="https://other-mirror.example/repost/999",
                content="转载正文",
                create_topic_directly=False,
            ),
        )
    )
    assert dup_prefix["deduplicated"] is True
    assert dup_prefix["dedup_reason"] == "title_similarity"
    assert dup_prefix["dedup_similarity"] == 1.0

    # Validation: both content and url empty must raise ValidationError
    with pytest.raises(ValidationError):
        ManualMaterialCreate(title="空正文无链接", url="", content="")


def test_source_material_counts_mixed_batch_and_fetch_due(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)

    for src in db_session.query(Source).all():
        src.last_fetched_at = now - timedelta(minutes=10)
        src.fetch_interval_minutes = 360
    db_session.commit()

    due_mock = service.create_source(
        db_session,
        SourceCreate(
            name="到期测试源 Alpha",
            source_type="rss",
            url="https://fixture.example.org/due-source-test",
            fetch_interval_minutes=60,
            tags=["独家标签XYZ", "Agent"],
            weight=10,
            is_active=True,
        ),
    )
    due_broken = service.create_source(
        db_session,
        SourceCreate(
            name="到期失败源 Gamma",
            source_type="rss",
            url="https://broken-due.example.com/rss",
            fetch_interval_minutes=60,
            tags=["测试"],
            weight=5,
            is_active=True,
        ),
    )
    fresh_src = service.create_source(
        db_session,
        SourceCreate(
            name="未到期测试源 Beta",
            source_type="rss",
            url="https://fixture.example.org/fresh-source-test",
            fetch_interval_minutes=360,
            tags=["工作流"],
            weight=2,
            is_active=True,
        ),
    )
    fresh_orm = db_session.get(Source, fresh_src["id"])
    assert fresh_orm is not None
    fresh_orm.last_fetched_at = now - timedelta(minutes=5)
    db_session.commit()
    assert compute_source_schedule(fresh_orm, now)[1] is False

    # Mock failed HTTP for due_broken
    fail_client = _FakeAsyncClient([_FakeStreamResponse(status_code=500)])
    monkeypatch.setattr(web_extractor.httpx, "AsyncClient", lambda **_kw: fail_client)
    monkeypatch.setattr(web_extractor.socket, "getaddrinfo", lambda *_a, **_kw: [])

    # fetch_due_sources runs both due sources (1 fixture + 1 failed https -> mixed!)
    due_res = _run_coro(service.fetch_due_sources(db_session))
    assert due_res["due_count"] == 2
    assert due_res["sources_processed"] == 2
    assert due_res["failed_sources_count"] == 1
    assert due_res["inserted_count"] == 2
    assert due_res["fetch_mode"] == "mixed"
    assert len(due_res["results"]) == 2
    assert any(
        r["source_id"] == due_broken["id"] and r["fetch_mode"] == "failed" and r["error_message"]
        for r in due_res["results"]
    )

    reloaded = service.list_sources(db_session, q="到期测试源 Alpha")
    assert len(reloaded) == 1
    assert reloaded[0]["material_count"] == 2
    assert reloaded[0]["is_due"] is False

    # Second fetch on due_mock hits URL dedup
    second = _run_coro(service.fetch_source(db_session, due_mock["id"]))
    assert second["inserted_count"] == 0
    assert second["url_dedup_count"] == 2
    assert second["dedup_details"][0]["reason"] == "url"


def test_opml_import_export_roundtrip(db_session: Session) -> None:
    sample_opml = """<?xml version="1.0" encoding="UTF-8"?>
    <opml version="2.0">
      <head><title>My AI Feeds</title></head>
      <body>
        <outline text="AI 前沿" title="AI 前沿">
          <outline type="rss" text="Hugging Face Blog" title="Hugging Face Blog"
                   xmlUrl="https://huggingface.co/blog/feed.xml" />
          <outline type="rss" text="OpenAI News" title="OpenAI News"
                   xmlUrl="https://openai.com/news/rss.xml?utm_source=opml" />
          <outline type="rss" text="Duplicate OpenAI" title="Duplicate OpenAI"
                   xmlUrl="https://openai.com/news/rss.xml" />
        </outline>
        <outline text="效率工具" title="效率工具">
          <outline type="rss" text="少数派" xmlUrl="https://sspai.com/feed" />
          <outline type="rss" text="XSS Bad" xmlUrl="javascript:alert(1)" />
          <outline type="rss" text="Local File Bad" xmlUrl="file:///etc/passwd" />
        </outline>
      </body>
    </opml>"""

    imported = service.import_opml(
        db_session,
        OpmlImportRequest(
            opml_xml=sample_opml,
            default_ip_topic="AI 提效实战派",
            default_weight=7,
            default_interval_minutes=180,
        ),
    )
    assert imported["total_found"] == 6
    assert imported["imported_count"] == 3
    assert imported["skipped_count"] == 3
    assert "javascript:alert(1)" in imported["skipped_urls"]
    assert "file:///etc/passwd" in imported["skipped_urls"]
    assert all(
        s["url"] not in ("javascript:alert(1)", "file:///etc/passwd") for s in imported["sources"]
    )
    hf = next(s for s in imported["sources"] if s["name"] == "Hugging Face Blog")
    assert "AI 前沿" in hf["tags"]
    assert hf["weight"] == 7

    # Re-importing the exact same OPML skips all 6
    reimported = service.import_opml(db_session, OpmlImportRequest(opml_xml=sample_opml))
    assert reimported["imported_count"] == 0
    assert reimported["skipped_count"] == 6

    # Export OPML and verify XML parses cleanly and contains imported feeds
    exported = service.export_opml(db_session)
    assert exported["filename"] == "contentforge-sources.opml"
    assert exported["source_count"] >= 3
    assert "https://huggingface.co/blog/feed.xml" in exported["opml_xml"]
    assert "https://sspai.com/feed" in exported["opml_xml"]


def test_material_edit_enrich_filters_delete_and_to_topic(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)

    mat = Material(
        source_id=None,
        title="短摘要素材待补全",
        url="https://example.org/short-article",
        summary="简短摘要",
        content="初始只有一行很短的摘要。",
        source_name="手动录入",
        tags=["TagSearchMagic"],
        published_at=now - timedelta(hours=1),
        fetched_at=now - timedelta(hours=1),
        url_hash=service.compute_url_hash("https://example.org/short-article"),
        title_fingerprint=service.compute_title_fingerprint("短摘要素材待补全"),
        is_manual=True,
        created_at=now - timedelta(hours=1),
    )
    db_session.add(mat)
    db_session.commit()
    db_session.refresh(mat)

    # 1. In-place edit (PUT) recomputes url_hash & title_fingerprint
    edited = service.update_material(
        db_session,
        mat.id,
        MaterialUpdate(
            title="已编辑标题：AI 工作流深度素材",
            url="https://example.org/updated-article?utm_source=test",
            tags=["TagSearchMagic", "AI"],
        ),
    )
    assert edited["title"] == "已编辑标题：AI 工作流深度素材"
    db_session.refresh(mat)
    assert mat.url_hash == service.compute_url_hash("https://example.org/updated-article")
    assert mat.title_fingerprint == service.compute_title_fingerprint("已编辑标题：AI 工作流深度素材")

    # 2. Full-text enrichment (POST /enrich-content) mocking extract_webpage
    async def _fake_extract(url: str) -> dict[str, Any]:
        return {
            "success": True,
            "url": url,
            "title": "原文标题",
            "summary": "抓回来的完整摘要",
            "content": "这是从原文链接抓取回来的长篇完整正文内容，包含详细数据、工作流步骤与实测结论，字数远超初始摘要。",
            "source_name": "example.org",
            "suggested_tags": ["工作流"],
            "error": None,
        }

    monkeypatch.setattr(service, "extract_webpage", _fake_extract)
    enriched = _run_coro(service.enrich_material_content(db_session, mat.id))
    assert enriched["enriched"] is True
    assert enriched["added_chars"] > 20
    assert enriched["error"] is None
    assert "工作流" in enriched["material"]["tags"]

    # Second enrich when content is already complete returns enriched=False & error=None
    enriched_again = _run_coro(service.enrich_material_content(db_session, mat.id))
    assert enriched_again["enriched"] is False
    assert enriched_again["added_chars"] == 0
    assert enriched_again["error"] is None

    # 3. Search by tag in q, exact tag, hours, only_manual
    assert len(service.list_materials(db_session, q="tagsearchmagic")) == 1
    assert len(service.list_materials(db_session, tag="TAGSEARCHMAGIC")) == 1
    assert any(m["id"] == mat.id for m in service.list_materials(db_session, hours=24, only_manual=True))

    # 4. material_to_topic + delete_material
    to_topic = service.material_to_topic(db_session, mat.id)
    created_topic = db_session.get(TopicBriefing, to_topic["topic_id"])
    assert created_topic is not None
    assert created_topic.is_manual is True
    assert created_topic.briefing_date == today_str()
    assert (
        db_session.query(TopicMaterialLink)
        .filter_by(topic_id=created_topic.id, material_id=mat.id)
        .first()
        is not None
    )

    deleted = service.delete_material(db_session, mat.id)
    assert deleted == {"deleted": True, "id": mat.id}
    db_session.refresh(created_topic)
    assert created_topic.source_count == 0
    with pytest.raises(HTTPException) as exc_info:
        service.delete_material(db_session, mat.id)
    assert exc_info.value.status_code == 404


def test_scheduler_persistence_and_router_order(db_session: Session) -> None:
    st1 = service.toggle_scheduler(db_session, enabled=True, tick_seconds=900)
    assert st1["enabled"] is True
    assert st1["tick_seconds"] == 900

    # A fresh SourcesScheduler instance must hydrate persisted enabled=True & tick_seconds=900
    restarted = SourcesScheduler()
    restarted_status = restarted.get_status(db_session)
    assert restarted_status["enabled"] is True
    assert restarted_status["tick_seconds"] == 900

    st2 = service.toggle_scheduler(db_session, enabled=False)
    assert st2["enabled"] is False

    # Verify ALL static routes precede /{source_id} and exist in OpenAPI
    route_paths = [getattr(r, "path", "") for r in sources_router.routes]
    dynamic_idx = route_paths.index("/{source_id}")
    for static_path in (
        "/health-summary",
        "/opml/import",
        "/opml/export",
        "/test-feed",
        "/fetch-all",
        "/fetch-due",
        "/cron/fetch-due",
        "/scheduler/status",
        "/scheduler/toggle",
        "/materials",
        "/materials/parse-url",
        "/materials/manual",
        "/materials/{material_id}",
        "/materials/{material_id}/to-topic",
        "/materials/{material_id}/enrich-content",
    ):
        assert static_path in route_paths
        assert route_paths.index(static_path) < dynamic_idx

    openapi_paths = app.openapi()["paths"]
    for full_path in (
        "/api/v1/sources/health-summary",
        "/api/v1/sources/opml/import",
        "/api/v1/sources/opml/export",
        "/api/v1/sources/cron/fetch-due",
        "/api/v1/sources/materials/{material_id}",
        "/api/v1/sources/materials/{material_id}/enrich-content",
    ):
        assert full_path in openapi_paths


def test_vercel_cloud_defaults_postgres_normalization_and_cron_auth(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Database URL normalization for Postgres/Neon
    assert (
        _normalize_database_url("postgres://user:pass@ep-demo.neon.tech/neondb?sslmode=require")
        == "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb?sslmode=require"
    )
    assert (
        _normalize_database_url("postgresql://user:pass@ep-demo.neon.tech/neondb")
        == "postgresql+psycopg://user:pass@ep-demo.neon.tech/neondb"
    )
    assert _normalize_database_url("sqlite:///./data/contentforge.db") == (
        "sqlite:///./data/contentforge.db"
    )

    # 2. Vercel env defaults: /tmp sqlite, /tmp state path, strict Fake-IP default false
    monkeypatch.setenv("VERCEL", "1")
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DATABASE_URL_POOLED", raising=False)
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    monkeypatch.delenv("SOURCES_STATE_FILE", raising=False)
    monkeypatch.delenv("SOURCES_ALLOW_PROXY_FAKE_IP", raising=False)

    cloud_settings = Settings(_env_file=None)
    assert cloud_settings.DATABASE_URL == "sqlite:////tmp/contentforge.db"
    assert state_store.get_state_file_path() == Path("/tmp/contentforge_sources_state.json")
    assert web_extractor._allow_proxy_fake_ip() is False

    # 3. _use_db_store activates on Postgres URL when SOURCES_STATE_FILE is unset
    monkeypatch.setattr(state_store.settings, "DATABASE_URL", "postgresql+psycopg://u:p@host/db")
    assert state_store._use_db_store() is True

    # 4. CRON_SECRET auth enforcement on cron_fetch_due_sources
    monkeypatch.setattr(sources_router_mod.settings, "CRON_SECRET", "")
    with pytest.raises(HTTPException) as missing_secret_exc:
        _run_coro(sources_router_mod.cron_fetch_due_sources(db_session, authorization="Bearer abc"))
    assert missing_secret_exc.value.status_code == 401

    monkeypatch.setattr(sources_router_mod.settings, "CRON_SECRET", "super-secret-token")
    with pytest.raises(HTTPException) as bad_token_exc:
        _run_coro(sources_router_mod.cron_fetch_due_sources(db_session, authorization="Bearer wrong"))
    assert bad_token_exc.value.status_code == 401

    ok_cron = _run_coro(
        sources_router_mod.cron_fetch_due_sources(
            db_session,
            authorization="Bearer super-secret-token",
        )
    )
    assert ok_cron["code"] == 0
    assert "due_count" in ok_cron["data"]
