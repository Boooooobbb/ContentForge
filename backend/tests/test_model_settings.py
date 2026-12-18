"""Browser overrides and fixed site models must keep credentials separate."""

import json
import socket

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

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


def test_independent_browser_settings(client: TestClient):
    before = client.get(URL).json()
    assert before["data"]["defaults"]["configured"] is False
    for kind in ("writing", "image"):
        assert before["data"][kind] == {"base_url": "", "model": ""}
    assert client.get("/api/v1/health").json()["data"]["llm_configured"] is False
    assert client.get("/api/v1/studio/image-config").json()["data"]["configured"] is False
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
        credentials = {"username": "TeamEditor", "password": "shared password for tests"}
        assert other.post("/api/v1/auth/login", json=credentials).is_success
        assert other.get(URL).json() == before
        assert other.get("/api/v1/health").json()["data"]["llm_model"] is None
    finally:
        other.close()
    assert client.patch(URL, json={"writing": None}).is_success
    assert client.get("/api/v1/health").json()["data"]["llm_model"] is None
    assert client.get("/api/v1/studio/image-config").json()["data"]["model"] == "painter"
    assert client.patch(URL, json={"image": None}).is_success
    assert client.get(URL).json() == before


def test_site_models_are_fixed_and_overrides_are_independent(client: TestClient, monkeypatch):
    monkeypatch.setattr(settings, "OPENAI_NEXT_API_KEY", SecretStr("test-site-key"))
    monkeypatch.setattr(service, "get_llm_client", llm.get_llm_client)
    calls = []

    async def send(self, request):
        calls.append((
            request.headers["host"], request.url.path,
            json.loads(request.content)["model"], request.headers["authorization"],
        ))
        if request.url.path.endswith("/generations"):
            return httpx.Response(200, json={"data": [{"url": "https://images.example/ok.png"}]})
        content = {"suggested_name": "测试", "title_formulas": ["标题"],
                   "opening_hook": "开头", "argument_slots": ["论点"]}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(content)}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(
        socket, "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))],
    )
    current = client.get(URL)
    assert current.json()["data"]["defaults"] == {
        "configured": True, "base_url": "https://api.openai-next.com/v1",
        "writing": "gpt-6.3-astra", "image": "gpt-image-2.6",
    }
    assert "test-site-key" not in current.text and "set-cookie" not in current.headers
    health = client.get("/api/v1/health").json()["data"]
    assert health["llm_model"] == "gpt-6.3-astra" and health["image_configured"]
    for base in (TEXT["base_url"], "https://api.openai-next.com/v1"):
        forged = {"base_url": base, "model": "another-model", "api_key": ""}
        assert client.patch(URL, json={"writing": forged}).status_code == 400
        assert client.post(f"{URL}/image/test", json=forged).status_code == 400
    assert not calls
    assert client.post(
        "/api/v1/templates/extract", json={"category": "deep_dive", "sample_articles": ["测试样文"]}
    ).is_success
    assert client.post("/api/v1/studio/generate-image", json={"prompt": "测试"}).is_success
    assert client.patch(URL, json={"writing": TEXT}).is_success
    assert client.get("/api/v1/health").json()["data"]["llm_model"] == "writer"
    assert client.get("/api/v1/studio/image-config").json()["data"]["model"] == "gpt-image-2.6"
    assert client.post(f"{URL}/writing/test", json={**TEXT, "api_key": ""}).is_success
    for kind in ("writing", "image"):
        response = client.post(f"{URL}/{kind}/test", content="null",
                               headers={"content-type": "application/json"})
        assert response.is_success and "test-site-key" not in response.text
    assert client.get(URL).json()["data"]["writing"]["model"] == "writer"
    assert client.patch(URL, json={"writing": None}).is_success
    assert client.get("/api/v1/health").json()["data"]["llm_model"] == "gpt-6.3-astra"
    site = [
        ("api.openai-next.com", "/v1/chat/completions", "gpt-6.3-astra", "Bearer test-site-key"),
        ("api.openai-next.com", "/v1/images/generations", "gpt-image-2.6", "Bearer test-site-key"),
    ]
    assert calls == site + [
        ("writer.example", "/v1/chat/completions", "writer", "Bearer test-text-key")
    ] + site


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
    draft_test = {**TEXT, "model": "writer-test", "api_key": ""}
    result = client.post(f"{URL}/writing/test", json=draft_test)
    assert result.json()["data"]["connected"]
    assert calls[-1][2:] == ("Bearer test-text-key", "writer-test")
    assert client.get(URL).json()["data"]["writing"]["model"] == "writer-2"
    assert (
        client.post(
            f"{URL}/writing/test", json={**draft_test, "base_url": IMAGE["base_url"]}
        ).status_code
        == 400
    )
    resolve("127.0.0.1")
    assert (
        client.post("/api/v1/studio/generate-image", json={"prompt": "测试配图"}).status_code == 400
    )
    assert len(calls) == 3


def test_weekly_features_removed(client: TestClient):
    assert "/api/v1/articles/weekly-target" not in app.openapi()["paths"]
    assert "weekly_target" not in client.get("/api/v1/articles").json()["data"]["meta"]
    assert "/api/v1/articles/weekly-review" not in app.openapi()["paths"]
    assert client.get("/api/v1/articles/weekly-review").status_code == 404


def test_tests_before_saving_and_article_asset(client: TestClient, monkeypatch: pytest.MonkeyPatch):
    png = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mNk+A8AAQUBAScY42YAAAAASUVORK5CYII="
    calls = []

    async def send(self, request):
        body = json.loads(request.content)
        calls.append(body)
        if request.headers["authorization"] != "Bearer test-image-key":
            return httpx.Response(
                401, json={"error": {"message": request.headers["authorization"]}}
            )
        if body["model"] == "invalid":
            return httpx.Response(200, json={"data": [{"b64_json": "not-an-image"}]})
        return httpx.Response(200, json={"data": [{"b64_json": png}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *a, **kw: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))],
    )
    image_id = client.get("/api/v1/articles").json()["data"]["items"][0]["id"]
    gallery = f"/api/v1/studio/articles/{image_id}/images"
    before = client.get(gallery).json()
    for kind in ("writing", "image"):
        fail = client.post(f"{URL}/{kind}/test", json=TEXT)
        assert fail.status_code == 502 and "401" in fail.text and "鉴权失败" in fail.text
        assert TEXT["api_key"] not in fail.text
    bad = client.post(f"{URL}/image/test", json={**IMAGE, "model": "invalid"})
    assert bad.status_code == 502
    preview = client.post(f"{URL}/image/test", json=IMAGE)
    assert preview.json()["data"]["image_url"] == "data:image/png;base64," + png
    assert calls[-1]["size"] == "1024x1024" and calls[-1]["n"] == 1
    assert client.get(gallery).json() == before
    assert client.get(URL).json()["data"]["image"]["model"] == ""
    payload = {"prompt": "一座山", "article_id": image_id}
    assert client.post("/api/v1/studio/generate-image", json=payload).status_code == 503
    assert client.patch(URL, json={"image": IMAGE}).is_success
    generated = client.post("/api/v1/studio/generate-image", json=payload)
    assert generated.is_success, generated.text
    result = generated.json()["data"]
    assert png not in generated.text
    assert result["image_url"] in result["markdown_snippet"]
    assert client.get(gallery).json()["data"][0] == result
    asset = client.get(result["image_url"])
    assert asset.headers["content-type"] == "image/png"
    assert asset.content.startswith(b"\x89PNG")
    assert len(calls) == 5
