import asyncio
import base64
import json
from contextlib import contextmanager
from io import BytesIO

import httpx
import pytest
from PIL import Image

from app.core.database import get_db
from app.core.llm import OpenAICompatibleLLMClient
from app.core.models import ArticleImage, Material, ReportImages, RuntimeKV
from app.main import app
from app.modules.studio import article_assets, service
from app.modules.studio.schemas import StudioGenerateRequest, StudioRegenerateRequest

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


def test_large_selection_survives_generation_archiving_and_rewrite(client, payload, monkeypatch):
    images = {f"{i:064x}": {"url": f"https://example.org/{i}.png"} for i in range(26)}
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.get(ReportImages, payload["material_ids"][0]).images = images
        db.commit()

    async def fetch(url, thumbnail):
        return "image/png", png()

    monkeypatch.setattr(article_assets, "fetch_image", fetch)
    payload["report_image_ids"] = list(images)
    payload["variant_count"] = 1
    article = client.post(BASE + "/generate", json=payload).json()["data"]
    assert article["content_markdown"].count("/assets/") == len(images)
    path = f"{BASE}/articles/{article['id']}/regenerate"
    rewritten = client.post(path, json={"variant_count": 1, "report_image_ids": list(images)})
    assert rewritten.json()["data"]["content_markdown"].count("/assets/") == len(images)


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
    assert len(events) == 3 and events[-1] == {"done": True}
    assert url in events[1]["variant"]["content_markdown"]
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
    assert result["changed_bodies"] == 1 + len(article["draft_variants"]) and not result["failed"]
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


@pytest.fixture
def with_images(client, payload, monkeypatch):
    async def fetch(*args):
        return "image/png", png()

    monkeypatch.setattr(article_assets, "fetch_image", fetch)
    article = client.post(BASE + "/generate", json=payload).json()["data"]
    path = f"{BASE}/articles/{article['id']}"
    url = f"http://testserver{path}/assets/{article_assets.key(URL)}"
    return article, path, url


def test_only_last_reference_releases_original_and_undo_swaps_files(client, with_images):
    article, path, url = with_images
    replacement = client.post(path + "/assets", json={"url": SECOND}).json()["data"]["url"]
    # One occurrence remains in this body. A staged picker asset is also safe.
    assert client.put(path, json={"content_markdown": f"![]({url})\n\n![]({url})"}).is_success
    assert client.put(path, json={"content_markdown": f"前言\n\n![]({url})"}).is_success
    assert client.put(path, json={"content_markdown": "保留文字"}).is_success
    assert client.get(url).status_code == client.get(replacement).status_code == 200
    active = client.post(path + "/select-variant", json={"variant_id": "var_2"}).json()["data"]
    change = {"content_markdown": f"![]({replacement})", "expected_updated_at": article["updated_at"]}
    assert client.put(path, json=change).status_code == 409
    assert client.get(url).content == png()
    change["expected_updated_at"] = active["updated_at"]
    saved = client.put(path, json=change).json()["data"]
    assert client.get(url).status_code == 404
    assert client.get(replacement).content == png()
    assert "archived_url" not in client.get(path + "/report-images").json()["data"][0]
    undo = {"expected_updated_at": saved["updated_at"], "content_markdown": active["content_markdown"]}
    endpoint = path + "/restore-image"
    assert client.post(endpoint, data=undo, files={"image": b"wrong"}).status_code == 409
    assert client.get(url).status_code == 404
    restored = client.post(endpoint, data=undo, files={"image": png()}).json()["data"]
    assert restored["content_markdown"] == active["content_markdown"]
    assert client.get(url).content == png()
    assert client.get(replacement).status_code == 404
    assert client.post(endpoint, data=undo, files={"image": png()}).status_code == 409
    assert client.put(path, json={"content_markdown": ""}).is_success
    assert client.get(url).status_code == 404
    assert client.post(path + "/assets", json={"url": URL}).json()["data"]["url"] == url
    assert client.get(url).content == png()


def test_generated_image_removed_from_gallery_and_restored_without_regenerating(client, with_images):
    article, path, _ = with_images
    aid = article["id"]
    url = f"http://testserver{path}/images/img_a"
    body = f"![插图]({url})"
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.add(RuntimeKV(key=f"ai_image:{aid}:img_a", value={"data": base64.b64encode(png()).decode()}))
        db.add(RuntimeKV(key=f"studio_images:{aid}", value={"items": [
            {"id": "img_a", "image_url": url}, {"id": "img_b", "image_url": url[:-1] + "b"},
        ]}))
        db.commit()
    assert client.put(path, json={"content_markdown": body}).is_success
    assert client.get(url).content == png()
    saved = client.put(path, json={"content_markdown": "正文"}).json()["data"]
    assert [image["id"] for image in saved["images"]] == ["img_b"]
    assert client.get(url).status_code == 404
    restored = client.post(path + "/restore-image", files={"image": png()}, data={
        "expected_updated_at": saved["updated_at"], "content_markdown": body,
    }).json()["data"]
    assert [image["id"] for image in restored["images"]] == ["img_a", "img_b"]
    assert client.get(url).content == png()


def test_late_streamed_variant_rearchives_removed_file(client, payload, monkeypatch):
    calls = []

    async def fetch(url, thumbnail):
        calls.append(url)
        return "image/png", png()

    monkeypatch.setattr(article_assets, "fetch_image", fetch)
    def edit(event):
        if "article" in event:
            article = event["article"]
            path = f"{BASE}/articles/{article['id']}"
            assert client.put(path, json={"content_markdown": "只保留文字"}).is_success
            assert client.get(f"{path}/assets/{article_assets.key(URL)}").status_code == 404

    with contextmanager(app.dependency_overrides[get_db])() as db:
        result = asyncio.run(service.generate_article_draft(
            db, StudioGenerateRequest(**payload), edit, asset_origin="http://testserver",
        ))
    assert calls == [URL, URL]
    current = client.get(BASE + "/context", params={"article_id": result["id"]}).json()["data"]["article"]
    assert current["content_markdown"] == "只保留文字"
    url = f"{BASE}/articles/{result['id']}/assets/{article_assets.key(URL)}"
    assert client.get(url).content == png()
    assert all(url in v["content_markdown"] for v in current["draft_variants"][1:])


def test_full_rewrite_releases_images_from_inactive_angles_only(client, with_images, payload):
    article, path, reused = with_images
    aid = article["id"]
    old = client.post(path + "/assets", json={"url": SECOND}).json()["data"]["url"]
    generated = f"http://testserver{path}/images/img_old"
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.add(RuntimeKV(key=f"ai_image:{aid}:img_old", value={"data": base64.b64encode(png()).decode()}))
        db.add(RuntimeKV(key=f"studio_images:{aid}", value={"items": [
            {"id": "img_old", "image_url": generated},
            {"id": "unused", "image_url": f"http://testserver{path}/images/unused"},
        ]}))
        db.commit()
    assert client.put(path, json={"content_markdown": f"![]({old})\n\n![]({generated})"}).is_success
    assert client.post(path + "/select-variant", json={"variant_id": "var_2"}).is_success
    assert client.get(old).is_success and client.get(generated).is_success
    result = client.post(path + "/regenerate", json=payload).json()["data"]
    assert len(result["draft_variants"]) == 2
    assert set(result["released_images"]) == {f"assets/{article_assets.key(SECOND)}", "images/img_old"}
    assert client.get(old).status_code == client.get(generated).status_code == 404
    assert client.get(reused).content == png()
    assert [i["id"] for i in client.get(path + "/images").json()["data"]] == ["unused"]


def test_stream_cleanup_waits_for_last_angle_and_preserves_edits(client, with_images, monkeypatch):
    article, path, late = with_images
    edited = client.post(path + "/assets", json={"url": SECOND}).json()["data"]["url"]
    unused = f"http://testserver{path}/images/img_old"
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.add(RuntimeKV(key=f"ai_image:{article['id']}:img_old", value={
            "data": base64.b64encode(png()).decode(),
        }))
        db.commit()
    assert client.put(path, json={"content_markdown": f"![]({edited})\n\n![]({unused})"}).is_success
    events = []

    def layout(body, *_args, **_kwargs):
        return f"结尾\n\n![]({URL})" if body.startswith("var_2") else body

    def receive(event):
        events.append(event)
        assert client.get(unused).status_code == (200 if "article" in event else 404)
        assert client.get(late).content == client.get(edited).content == png()
        if "article" in event:
            assert late not in event["article"]["content_markdown"]
            assert client.put(path, json={"content_markdown": f"手动编辑\n\n![]({edited})"}).is_success
        else:
            assert client.post(path + "/select-variant", json={"variant_id": event["variant"]["id"]}).is_success

    monkeypatch.setattr(service, "insert_images", layout)
    with contextmanager(app.dependency_overrides[get_db])() as db:
        asyncio.run(service.regenerate_article_draft(
            db, article["id"], StudioRegenerateRequest(), receive, asset_origin="http://testserver",
        ))
    assert len(events) == 2 and late in events[-1]["variant"]["content_markdown"]
    assert events[-1]["released_images"] == ["images/img_old"]
    current = client.get(BASE + "/context", params={"article_id": article["id"]}).json()["data"]["article"]
    assert current["selected_variant_id"] == events[1]["variant"]["id"]
    assert "手动编辑" in current["draft_variants"][0]["content_markdown"]


def test_interrupted_rewrite_defers_cleanup_until_successful_retry(client, with_images, monkeypatch):
    _, path, old = with_images
    adapter = service.get_llm_client()
    original = adapter._call_json

    async def fail_last(system, user, **kwargs):
        if json.loads(user)["variant_id"] == "var_2":
            raise httpx.ReadTimeout("timeout")
        return await original(system, user, **kwargs)

    monkeypatch.setattr(adapter, "_call_json", fail_last)
    request = {"report_image_ids": ["b" * 64]}
    endpoint = path + "/regenerate?stream=true"
    partial = [json.loads(line) for line in client.post(endpoint, json=request).iter_lines() if line]
    assert len(partial) == 2 and partial[-1] == {"done": True}
    assert client.get(old).content == png()
    assert client.put(path, json={"content_markdown": "重试前保存"}).is_success
    monkeypatch.setattr(adapter, "_call_json", original)
    complete = [json.loads(line) for line in client.post(endpoint, json=request).iter_lines() if line]
    assert len(complete) == 3 and complete[-1] == {"done": True}
    assert "released_images" not in complete[0]["article"]
    assert complete[1]["released_images"] == [f"assets/{article_assets.key(URL)}"]
    assert client.get(old).status_code == 404
    assert client.get(path + "/assets/" + article_assets.key(SECOND)).content == png()
