"""Pure sync/coroutine unit tests for DeepSeek & OpenAI-compatible LLM adapter."""

from __future__ import annotations

from collections.abc import Coroutine
from typing import Any, Self

import httpx
import pytest
from fastapi import HTTPException

from app.core import llm
from app.core.config import settings
from app.main import health_check


def _run_coro(coro: Coroutine[Any, Any, Any]) -> Any:
    try:
        coro.send(None)
    except StopIteration as stop:
        return stop.value
    raise AssertionError("Coroutine unexpectedly suspended for real async I/O")


class _FakeAsyncHttpClient:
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
        return self._handler(url, headers or {}, json or {}, len(self.calls))

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *_args: object) -> bool:
        return False


def test_parse_json_object_and_endpoint_normalization() -> None:
    assert llm._normalize_chat_endpoint("https://api.deepseek.com/v1") == (
        "https://api.deepseek.com/v1/chat/completions"
    )
    assert llm._normalize_chat_endpoint("https://api.deepseek.com/v1/") == (
        "https://api.deepseek.com/v1/chat/completions"
    )
    assert llm._normalize_chat_endpoint("https://api.deepseek.com/v1/chat/completions") == (
        "https://api.deepseek.com/v1/chat/completions"
    )

    assert llm._parse_json_object('{"ok": 1}') == {"ok": 1}
    assert llm._parse_json_object('```json\n{"ok": 2}\n```') == {"ok": 2}
    assert (
        llm._parse_json_object('<think>思考过程...</think>\n```json\n{"ok": 3}\n```')
        == {"ok": 3}
    )
    assert llm._parse_json_object('说明文字如下：\n{"ok": 4}\n谢谢') == {"ok": 4}

    with pytest.raises(ValueError):
        llm._parse_json_object("no json here")


def test_deepseek_chat_and_reasoner_payload_and_response_format_retry(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Standard deepseek-chat sends temperature + response_format; retries once if 400 mentions response_format
    fake_client = _FakeAsyncHttpClient(
        lambda url, _h, payload, idx: (
            httpx.Response(
                400,
                request=httpx.Request("POST", url),
                json={"error": {"message": "response_format json_object not supported"}},
            )
            if idx == 1
            else httpx.Response(
                200,
                request=httpx.Request("POST", url),
                json={
                    "choices": [
                        {
                            "message": {
                                "content": '{"clusters": [{"title": "话题一", "one_line_summary": "摘要", "why_worth_writing": "值得写", "material_ids": [1], "recommended_category": "quick_comment", "timeliness_score": 88}]}'
                            }
                        }
                    ]
                },
            )
        )
    )
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda timeout=120.0: fake_client)

    chat_client = llm.OpenAICompatibleLLMClient(
        api_key="sk-test",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
    )
    clusters = _run_coro(
        chat_client.cluster_materials(
            [{"id": 1, "title": "材料1", "summary": "内容", "source_name": "RSS"}],
            ["AI"],
        )
    )
    assert len(clusters) == 1
    assert clusters[0]["title"] == "话题一"
    assert len(fake_client.calls) == 2
    assert "response_format" in fake_client.calls[0]["json"]
    assert fake_client.calls[0]["json"]["temperature"] == 0.4
    assert "response_format" not in fake_client.calls[1]["json"]

    # 2. deepseek-reasoner omits temperature & response_format from start and strips <think> tags
    reasoner_client_mock = _FakeAsyncHttpClient(
        lambda url, _h, _payload, _idx: httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={
                "choices": [
                    {
                        "message": {
                            "content": '<think>internal chain of thought</think>\n{"clusters": [{"title": "推理模型话题", "one_line_summary": "摘要", "why_worth_writing": "原因", "material_ids": [1], "recommended_category": "deep_dive", "timeliness_score": 90}]}'
                        }
                    }
                ]
            },
        )
    )
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda timeout=120.0: reasoner_client_mock)

    r1_client = llm.OpenAICompatibleLLMClient(
        api_key="sk-test",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-reasoner",
    )
    r1_clusters = _run_coro(
        r1_client.cluster_materials(
            [{"id": 1, "title": "材料1", "summary": "内容", "source_name": "RSS"}],
            ["AI"],
        )
    )
    assert r1_clusters[0]["title"] == "推理模型话题"
    sent_json = reasoner_client_mock.calls[0]["json"]
    assert "temperature" not in sent_json
    assert "response_format" not in sent_json


def test_real_llm_surfaces_explicit_errors_without_silent_mock_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Missing API key -> 503
    no_key_client = llm.OpenAICompatibleLLMClient(
        api_key="",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
    )
    with pytest.raises(HTTPException) as exc_503:
        _run_coro(
            no_key_client.extract_template("deep_dive", ["样文一：实测内容"])
        )
    assert exc_503.value.status_code == 503
    assert "LLM_API_KEY" in exc_503.value.detail

    # HTTP 401 / 402 / 404 / 429 -> 502 with clear guidance and NO key leaked
    for status, expected_phrase in [
        (401, "401"),
        (402, "余额不足"),
        (404, "404"),
        (429, "429"),
    ]:
        err_http = _FakeAsyncHttpClient(
            lambda url, _h, _payload, _idx, s=status: httpx.Response(
                s,
                request=httpx.Request("POST", url),
                json={"error": {"message": f"upstream error {s}"}},
            )
        )
        monkeypatch.setattr(llm.httpx, "AsyncClient", lambda timeout=120.0, c=err_http: c)

        client = llm.OpenAICompatibleLLMClient(
            api_key="sk-secret-do-not-leak",
            base_url="https://api.deepseek.com/v1",
            model="deepseek-chat",
            )
        with pytest.raises(HTTPException) as exc_info:
            _run_coro(
                client.extract_template("deep_dive", ["样文正文内容"])
            )
        assert exc_info.value.status_code == 502
        assert expected_phrase in exc_info.value.detail
        assert "sk-secret-do-not-leak" not in exc_info.value.detail

    # Timeout -> 504
    class _TimeoutHttpClient(_FakeAsyncHttpClient):
        async def post(
            self,
            url: str,
            *,
            headers: dict[str, str] | None = None,
            json: dict[str, Any] | None = None,
        ) -> httpx.Response:
            raise httpx.ReadTimeout("timed out", request=httpx.Request("POST", url))

    monkeypatch.setattr(
        llm.httpx, "AsyncClient", lambda timeout=120.0: _TimeoutHttpClient(None)
    )
    timeout_client = llm.OpenAICompatibleLLMClient(
        api_key="sk-test",
        base_url="https://api.deepseek.com/v1",
        model="deepseek-chat",
        timeout=90.0,
    )
    with pytest.raises(HTTPException) as exc_504:
        _run_coro(
            timeout_client.generate_draft(
                {"title": "选题"},
                [{"id": 1, "title": "素材", "summary": "摘要"}],
                {"name": "模板"},
            )
        )
    assert exc_504.value.status_code == 504
    assert "90" in exc_504.value.detail

    # Malformed non-JSON output -> 502
    bad_json_http = _FakeAsyncHttpClient(
        lambda url, _h, _payload, _idx: httpx.Response(
            200,
            request=httpx.Request("POST", url),
            json={"choices": [{"message": {"content": "Not valid JSON at all"}}]},
        )
    )
    monkeypatch.setattr(llm.httpx, "AsyncClient", lambda timeout=120.0: bad_json_http)
    with pytest.raises(HTTPException) as exc_json:
        _run_coro(
            timeout_client.trial_preview(
                {"name": "模板"},
                {"title": "选题"},
                [{"id": 1, "title": "素材", "summary": "摘要"}],
            )
        )
    assert exc_json.value.status_code == 502
    assert "JSON" in exc_json.value.detail


def test_get_llm_client_and_health_check(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LLM_MODE", "mock")
    monkeypatch.setattr(settings, "LLM_API_KEY", "")

    with pytest.raises(HTTPException) as error:
        llm.get_llm_client()
    assert error.value.status_code == 503
    assert health_check()["data"]["llm_configured"] is False

    monkeypatch.setattr(settings, "LLM_MODE", "deepseek")
    monkeypatch.setattr(settings, "LLM_BASE_URL", "https://api.openai.com/v1")
    monkeypatch.setattr(settings, "LLM_MODEL", "deepseek-chat")
    monkeypatch.setattr(settings, "LLM_API_KEY", "sk-live")
    client = llm.get_llm_client()
    assert isinstance(client, llm.OpenAICompatibleLLMClient)
    assert client.base_url == "https://api.deepseek.com/v1"

    live_health = health_check()["data"]
    assert live_health["llm_mode"] == "deepseek"
    assert live_health["llm_model"] == "deepseek-chat"
    assert live_health["llm_configured"] is True

    monkeypatch.setattr(settings, "LLM_API_KEY", "")
    unconfigured_health = health_check()["data"]
    assert unconfigured_health["llm_configured"] is False
