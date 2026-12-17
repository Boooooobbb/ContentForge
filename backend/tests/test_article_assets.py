import asyncio
import json
from contextlib import contextmanager
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.core.database import get_db
from app.core.llm import OpenAICompatibleLLMClient
from app.core.models import ArticleImage, Material, ReportImages
from app.main import app
from app.modules.studio import article_assets, service

BASE = "/api/v1/studio"
URL = "https://media.example.org/chart.png?a=1&b=2"
SECOND = "https://media.example.org/other.png"
PROXY = "https://aihot.news/api/img-proxy?u=chart"


def png():
    out = BytesIO()
    Image.new("RGB", (120, 100), "#edb577").save(out, "PNG")
    return out.getvalue()


@pytest.fixture
def payload(client, monkeypatch):
    with contextmanager(app.dependency_overrides[get_db])() as db:
        report = Material(url="https://example.org/story", title="新闻", source_name="示例",
                          tags=["AIHOT 报道"], content="对比表")
        db.add(report)
        db.flush()
        mid = report.id
        db.add(ReportImages(material_id=mid, report_url=report.url, images={
            "a" * 64: {"url": URL, "thumbnail": PROXY}, "b" * 64: {"url": SECOND},
        }))
        db.commit()
    adapter = OpenAICompatibleLLMClient("test", "https://example.org", "test")

    async def generate(_system, user, **_kwargs):
        slot = json.loads(user)["variant_id"]
        return {"title_options": [slot], "outline": ["开头"],
                "content_markdown": slot + " 对比表[1]\n\n{{CF_IMAGE_1}}\n\n尾段"}

    async def vision(*_args):
        return []

    monkeypatch.setattr(adapter, "_call_json", generate)
    monkeypatch.setattr(service, "get_llm_client", lambda: adapter)
    monkeypatch.setattr(service, "vision_parts", vision)
    return {"topic_id": 1, "template_id": 1, "material_ids": [mid], "report_image_ids": ["a" * 64]}


def test_stream_assets_are_durable_reused_and_deleted_with_article(client, payload, monkeypatch):
    downloads = []

    async def fetch(url, thumbnail):
        downloads.append((url, thumbnail))
        return "image/png", png()

    monkeypatch.setattr(article_assets, "fetch_image", fetch)
    result = client.post(BASE + "/generate?stream=true", json=payload)
    events = [json.loads(line) for line in result.iter_lines() if line]
    article = events[0]["article"]
    path = f"{BASE}/articles/{article['id']}"
    url = f"http://testserver{path}/assets/{article_assets.key(URL)}"
    assert url in article["content_markdown"]
    assert all(url in e["variant"]["content_markdown"] for e in events[1:3])
    assert downloads == [(URL, PROXY)]
    assert client.get(url).content == png()
    assert url in client.post(path + "/export-wechat").json()["data"]["html"]
    assert client.get(path + "/report-images").json()["data"][0]["archived_url"] == url
    assert client.post(path + "/assets", json={"url": URL}).json()["data"]["url"] == url
    assert client.post(path + "/assets", json={"url": "https://other.example/x"}).status_code == 409
    assert len(downloads) == 1
    other = client.post(path + "/assets", json={"url": SECOND}).json()["data"]["url"]
    assert client.get(other).content == png()
    updated = client.put(path, json={"content_markdown": f"![]({SECOND})"}).json()["data"]
    assert updated["content_markdown"] == f"![]({other})"
    assert client.delete(f"/api/v1/articles/{article['id']}", params={
        "expected_updated_at": updated["updated_at"],
    }).is_success
    assert client.get(url).status_code == client.get(other).status_code == 404


def test_repair_preserves_all_text_and_offsets(client, payload, monkeypatch):
    online = False

    async def fetch(*args):
        return ("image/png", png()) if online else None

    monkeypatch.setattr(article_assets, "fetch_image", fetch)
    article = client.post(BASE + "/generate", json=payload).json()["data"]
    path = f"{BASE}/articles/{article['id']}"
    assert URL in article["content_markdown"]
    assert client.post(path + "/assets", json={"url": SECOND}).status_code == 502
    start = article["content_markdown"].index("尾段")
    assert client.post(path + "/annotations", json={
        "selected_text": "尾段", "start_offset": start, "end_offset": start + 2, "comment": "精简",
    }).is_success
    online = True
    params = {"expected_updated_at": article["updated_at"]}
    result = client.post(path + "/archive-images", params=params).json()["data"]
    assert result["changed_bodies"] == 4 and not result["failed"]
    assert client.post(path + "/archive-images", params=params).status_code == 409
    stored = client.get(BASE + "/context", params={"article_id": article["id"]}).json()["data"]["article"]
    url = f"http://testserver{path}/assets/{article_assets.key(URL)}"
    for old, new in zip(article["draft_variants"], stored["draft_variants"], strict=True):
        assert old["content_markdown"].replace(URL, url) == new["content_markdown"]
    assert stored["annotations"][0]["start_offset"] == stored["content_markdown"].index("尾段")
    params["expected_updated_at"] = stored["updated_at"]
    assert not client.post(path + "/archive-images", params=params).json()["data"]["changed_bodies"]
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.query(ArticleImage).count() == 1


def test_proxy_fallback_and_invalid_files(monkeypatch):
    def respond(request):
        assert request.url.host == "aihot.news"
        return httpx.Response(200, content=png())

    real = httpx.AsyncClient
    monkeypatch.setattr(httpx, "AsyncClient", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    assert asyncio.run(article_assets.fetch_image("https://127.0.0.1/a", PROXY)) == ("image/png", png())
    assert asyncio.run(article_assets.fetch_image("https://127.0.0.1/a", URL)) is None
    assert article_assets._validate(b"<html>blocked</html>") is None
