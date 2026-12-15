"""Model settings must be scoped to the browser, including during generation."""

import json
import socket

import httpx
import pytest
from fastapi.testclient import TestClient

from app.core import llm
from app.core.config import settings
from app.main import app
from app.modules.templates import service

URL = "/api/v1/settings/models"
TEXT = {"base_url": "https://writer.example/v1", "model": "writer", "api_key": "test-text-key"}
IMAGE = {
    "base_url": "https://images.example/v1/images/generations",
    "model": "painter",
    "api_key": "test-image-key",
}


def test_independent_browser_settings(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(settings, "LLM_MODEL", "default-model")
    monkeypatch.setattr(settings, "LLM_MODE", "openai")
    monkeypatch.setattr(settings, "IMAGE_MODE", "placeholder")
    before = client.get(URL).json()
    saved = client.patch(URL, json={"writing": TEXT, "image": IMAGE})
    assert saved.status_code == 200
    assert "HttpOnly" in saved.headers["set-cookie"]
    current = client.get(URL)
    assert current.json()["data"]["writing"]["model"] == "writer"
    assert "no-store" in current.headers["cache-control"]
    for provider in (TEXT, IMAGE):
        assert provider["api_key"] not in current.text + saved.text + saved.headers["set-cookie"]
    assert client.get("/api/v1/health").json()["data"]["llm_model"] == "writer"
    assert client.get("/api/v1/studio/image-config").json()["data"]["model"] == "painter"
    other = TestClient(app)
    try:
        assert other.get(URL).json() == before
        assert other.get("/api/v1/health").json()["data"]["llm_model"] == "default-model"
    finally:
        other.close()
    assert client.patch(URL, json={"writing": None}).is_success
    assert client.get("/api/v1/health").json()["data"]["llm_model"] == "default-model"
    assert client.get("/api/v1/studio/image-config").json()["data"]["model"] == "painter"
    assert client.patch(URL, json={"image": None}).is_success
    assert client.get(URL).json() == before


def test_changes_require_own_key_and_are_atomic(client: TestClient):
    no_key = {**TEXT, "api_key": ""}
    assert client.patch(URL, json={"writing": no_key}).status_code == 400
    assert client.patch(URL, json={"writing": TEXT}).is_success
    no_key["base_url"] = IMAGE["base_url"]
    result = client.patch(URL, json={"writing": no_key, "image": IMAGE})
    assert result.status_code == 400
    current = client.get(URL).json()["data"]
    assert current["writing"]["base_url"] == TEXT["base_url"]
    assert not current["image"]["model"]


@pytest.mark.parametrize(
    "base",
    [
        "http://api.example",
        "https://127.0.0.1",
        "https://user@api.example",
        "https://api.example?key=1",
    ],
)
def test_invalid_provider(client: TestClient, base: str):
    response = client.patch(URL, json={"writing": {**TEXT, "base_url": base}})
    assert response.status_code == 400
    assert TEXT["api_key"] not in response.text


def test_provider_requests(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(service, "get_llm_client", llm.get_llm_client)
    calls = []

    async def send(self, request):
        assert request.url.host == "1.1.1.1"
        assert request.extensions["sni_hostname"] == request.headers["host"]
        calls.append(
            (
                request.headers["host"],
                request.url.path,
                request.headers["authorization"],
                json.loads(request.content)["model"],
            )
        )
        if request.url.path.endswith("/generations"):
            return httpx.Response(200, json={"data": [{"url": "https://images.example/test.jpg"}]})
        result = {
            "suggested_name": "测试",
            "title_formulas": ["标题"],
            "opening_hook": "开头",
            "argument_slots": ["论点"],
        }
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(result)}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)

    def resolve(ip):
        monkeypatch.setattr(
            socket,
            "getaddrinfo",
            lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, 443))],
        )

    resolve("1.1.1.1")
    assert client.patch(URL, json={"writing": TEXT, "image": IMAGE}).is_success
    updated = {**TEXT, "api_key": "", "model": "writer-2"}
    assert client.patch(URL, json={"writing": updated}).is_success
    text = client.post(
        "/api/v1/templates/extract", json={"category": "deep_dive", "sample_articles": ["测试样文"]}
    )
    assert text.is_success, text.text
    image = client.post("/api/v1/studio/generate-image", json={"prompt": "测试配图"})
    assert image.is_success, image.text
    assert calls == [
        ("writer.example", "/v1/chat/completions", "Bearer test-text-key", "writer-2"),
        ("images.example", "/v1/images/generations", "Bearer test-image-key", "painter"),
    ]
    resolve("127.0.0.1")
    assert (
        client.post("/api/v1/studio/generate-image", json={"prompt": "测试配图"}).status_code == 400
    )
    assert len(calls) == 2


def test_weekly_review_remains(client: TestClient):
    assert "/api/v1/articles/weekly-target" not in app.openapi()["paths"]
    assert "weekly_target" not in client.get("/api/v1/articles").json()["data"]["meta"]
    assert client.get("/api/v1/articles/weekly-review").is_success
