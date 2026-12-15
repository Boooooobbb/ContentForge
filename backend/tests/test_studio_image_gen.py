"""Pure sync/coroutine unit tests for pluggable Studio AI image generation & Markdown image rendering."""

from __future__ import annotations

from collections.abc import Coroutine, Generator
from typing import Any, Self

import httpx
import pytest
from fastapi import HTTPException
from sample_data import seed_database
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.core import image_gen
from app.core.database import Base
from app.core.models import Article
from app.main import health_check
from app.modules.studio import router as studio_router
from app.modules.studio import service as studio_service
from app.modules.studio.schemas import StudioImageGenerateRequest


def _run_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("Coroutine unexpectedly suspended for real async I/O")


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


def test_unconfigured_image_generation_is_blocked(
    db_session: Session,
) -> None:

    cfg_resp = studio_router.get_studio_image_config()
    assert cfg_resp["code"] == 0
    assert cfg_resp["data"]["mode"] == "unconfigured"
    assert cfg_resp["data"]["configured"] is False
    assert len(cfg_resp["data"]["supported_ratios"]) >= 4

    health = health_check()["data"]
    assert health["image_mode"] == "unconfigured"
    assert health["image_configured"] is False

    article = db_session.query(Article).first()
    assert article is not None

    req = StudioImageGenerateRequest(
        article_id=article.id,
        prompt="极简书桌上一台笔记本电脑与手写提纲，暖米色纸张纹理",
        style="editorial_minimal",
        aspect_ratio="2.35:1",
        usage="cover",
        alt_text="公众号封面配图",
    )
    with pytest.raises(HTTPException) as missing:
        _run_coro(studio_service.generate_studio_image(db_session, req))
    assert missing.value.status_code == 503
    assert studio_service.list_article_images(db_session, article.id) == []

    # Reject unsupported style/ratio cleanly
    with pytest.raises(HTTPException) as bad_ratio:
        _run_coro(
            studio_service.generate_studio_image(
                db_session,
                StudioImageGenerateRequest(prompt="test", aspect_ratio="99:1"),
            )
        )
    assert bad_ratio.value.status_code == 400


def test_openai_compatible_image_client_and_wechat_html_images(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _FakeHttpClient:
        def __init__(self, handler: Any) -> None:
            self._handler = handler
            self.calls: list[dict[str, Any]] = []

        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            self.calls.append({"url": url, "headers": headers or {}, "json": json or {}})
            return self._handler(url, json or {})

        async def __aenter__(self) -> Self:
            return self

        async def __aexit__(self, *_args: object) -> bool:
            return False

    fake = _FakeHttpClient(
        lambda url, _payload: httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "data": [
                    {
                        "b64_json": "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII=",
                        "revised_prompt": "refined prompt",
                    }
                ]
            },
        )
    )
    monkeypatch.setattr(image_gen.httpx, "AsyncClient", lambda timeout=90.0: fake)

    client = image_gen.OpenAICompatibleImageClient(
        api_key="sk-img-secret",
        base_url="https://api.example.com/v1",
        model="gpt-image-1",
    )
    res = _run_coro(
        client.generate_image(
            prompt="workflow architecture",
            style="tech_diagram",
            aspect_ratio="16:9",
            usage="diagram",
            alt_text="工作流示意",
        )
    )
    assert res["image_url"].startswith("data:image/png;base64,iVBOR")
    assert fake.calls[0]["json"]["size"] == "1536x1024"
    assert fake.calls[0]["url"] == "https://api.example.com/v1/images/generations"
    assert fake.calls[0]["json"]["model"] == "gpt-image-1"

    # Markdown -> WeChat HTML safely renders valid images & strips unsafe schemes
    md = (
        "# 标题\n\n"
        "![安全插图](https://cdn.example.com/chart.png)\n\n"
        "![危险图](javascript:alert(1))\n\n"
        "正文段落。"
    )
    html_out = studio_service._markdown_to_wechat_html(md)
    assert '<img src="https://cdn.example.com/chart.png"' in html_out
    assert "<figcaption" in html_out
    assert "javascript:" not in html_out

    plain_out = studio_service._markdown_to_plain_text(md)
    assert "[配图：安全插图]" in plain_out
