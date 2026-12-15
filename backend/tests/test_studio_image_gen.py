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
from app.core.config import settings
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


def test_placeholder_image_generation_and_persistence(
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "IMAGE_MODE", "placeholder")
    monkeypatch.setattr(settings, "IMAGE_API_KEY", "")
    monkeypatch.setattr(settings, "IMAGE_BASE_URL", "")

    cfg_resp = studio_router.get_studio_image_config()
    assert cfg_resp["code"] == 0
    assert cfg_resp["data"]["mode"] == "placeholder"
    assert cfg_resp["data"]["configured"] is False
    assert len(cfg_resp["data"]["supported_ratios"]) >= 4

    health = health_check()["data"]
    assert health["image_mode"] == "placeholder"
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
    generated = _run_coro(studio_service.generate_studio_image(db_session, req))
    assert generated["provider"] == "placeholder"
    assert generated["is_placeholder"] is True
    assert generated["image_url"].startswith("data:image/svg+xml;base64,")
    assert generated["markdown_snippet"].startswith("![公众号封面配图](data:image/svg+xml;base64,")
    assert generated["width"] == 1200 and generated["height"] == 510

    gallery = studio_service.list_article_images(db_session, article.id)
    assert len(gallery) == 1
    assert gallery[0]["id"] == generated["id"]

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
                        "b64_json": "AAAA",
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
    assert res["is_placeholder"] is False
    assert res["image_url"] == "data:image/png;base64,AAAA"
    assert fake.calls[0]["url"] == "https://api.example.com/v1/images/generations"
    assert fake.calls[0]["json"]["model"] == "gpt-image-1"

    # Markdown -> WeChat HTML safely renders valid images & strips unsafe schemes
    md = (
        "# 标题\n\n"
        "![安全插图](https://cdn.example.com/chart.png)\n\n"
        "![危险图](javascript:alert(1))\n\n"
        "正文段落。"
    )
    html_out = studio_service._markdown_to_wechat_html(md, [])
    assert '<img src="https://cdn.example.com/chart.png"' in html_out
    assert "<figcaption" in html_out
    assert "javascript:" not in html_out

    plain_out = studio_service._markdown_to_plain_text(md)
    assert "[配图：安全插图]" in plain_out
