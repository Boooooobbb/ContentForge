import asyncio
import json
import socket
from contextlib import contextmanager

import httpx
import pytest
from fastapi import HTTPException

from app.core import llm
from app.core.database import get_db
from app.core.models import Material, ReportImages, RuntimeKV, TopicBriefing, TopicMaterialLink
from app.main import app
from app.modules.sources import stories
from app.modules.studio import service
from app.modules.studio.report_images import ReportImage, insert_images, layout_selected_images


@pytest.fixture(autouse=True)
def isolated_cache():
    stories._cache.clear()
    yield
    stories._cache.clear()


def test_timeline_preview_survives_cold_starts_and_failed_refresh(client, monkeypatch):
    with contextmanager(app.dependency_overrides[get_db])() as db:
        item = Material(url="https://aihot.news/items/original", title="事件", source_name="AIHOT")
        topic = TopicBriefing(title="新选题")
        db.add_all([item, topic])
        db.flush()
        mid, tid = item.id, topic.id
        db.add(TopicMaterialLink(topic_id=tid, material_id=mid))
        db.commit()

    calls = []
    offline = False

    async def read(path):
        calls.append(path)
        if offline:
            raise HTTPException(502, "offline")
        if path.startswith("/items/"):
            return "/story/12345678-abcd-abcd-abcd-123456789abc"
        return ("事件：测试\n1 篇报道 · 1 个信源\n报道时间线\n"
                f"1. 12-15 09:10 · 媒体 · [版本{len(calls)}](https://aihot.news/items/a)")

    monkeypatch.setattr(stories, "_read", read)
    path = f"/api/v1/sources/materials/{mid}/story"

    def preview():
        data = client.get(f"/api/v1/studio/context?topic_id={tid}").json()["data"]
        return data["timeline_preview"]

    def age_cache(seconds):
        stories._cache.clear()
        with contextmanager(app.dependency_overrides[get_db])() as db:
            row = db.get_one(RuntimeKV, f"aihot:timeline:{mid}")
            row.value = {**row.value, "checked": row.value["checked"] - seconds}
            db.commit()

    assert preview() is None and not calls
    first = client.get(path).json()["data"]
    stories._cache.clear()
    assert client.get(path).json()["data"] == first
    assert preview()["story"] == first and preview()["fresh_ms"] > 0
    assert len(calls) == 2
    age_cache(90)
    assert preview() == {"material_id": mid, "story": first, "fresh_ms": 0}
    assert len(calls) == 2
    updated = client.get(path).json()["data"]
    assert updated != first and preview()["story"] == updated
    assert len(calls) == 3 and calls[-1].startswith("/api/v1/agent/stories/")
    offline = True
    assert client.get(path + "?refresh=true").status_code == 502
    assert preview()["story"] == updated
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.get_one(Material, mid).url = "https://aihot.news/items/replaced"
        db.commit()
    assert preview() is None


def test_event_to_citations(client, monkeypatch):
    with contextmanager(app.dependency_overrides[get_db])() as db:
        event = Material(url="https://aihot.news/items/event", title="事件", source_name="AIHOT")
        db.add(event)
        db.commit()
        path = f"/api/v1/sources/materials/{event.id}"

    async def read(path):
        if path == "/items/event":
            return "/story/12345678-abcd-abcd-abcd-123456789abc"
        if path.startswith("/api/v1/agent/stories/"):
            return """事件：测试
2 篇报道 · 2 个信源
事件综述：测试综述
报道时间线
1. 12-15 12:32 · 团队（一手） · [首发](https://aihot.news/items/a)
2. 12-15 10:32 · 媒体 · [报道](https://aihot.news/items/b)"""
        return f'<meta name="description" content="摘要"><a href="https://example.org{path}">打开原文</a>'

    monkeypatch.setattr(stories, "_read", read)
    story = client.get(path + "/story").json()["data"]
    assert story["summary"] == "测试综述"
    assert story["reports"][0]["primary"]
    assert story["reports"][1]["time"] == "12-15 10:32"
    assert client.get("/api/v1/sources/reports/a").json()["data"]["summary"] == "摘要"
    select = path + "/reports"
    assert client.post(select, json=["unknown"]).status_code == 409
    for keys in ([], ["a"] * 51):
        assert client.post(select, json=keys).status_code == 422
    reports = client.post(select, json=["b", "a", "b"]).json()["data"]
    ids = [r["id"] for r in reports]
    assert len(set(ids)) == len(ids) == 2
    assert client.post(select, json=["b"]).json()["data"][0]["id"] == ids[0]
    payload = {"topic_id": 1, "template_id": 1, "material_ids": ids, "personal_viewpoint": "核验信息"}
    generate = "/api/v1/studio/generate"
    assert client.post(generate, json={**payload, "material_ids": ids + [99999]}).status_code == 409
    article = client.post(generate, json=payload).json()["data"]
    assert [r["material_id"] for r in article["citations"]] == ids
    assert article["citations"][0]["url"] == "https://example.org/items/b"


def test_picked_report_images_in_variants_and_export(client, monkeypatch):
    # If neither host responds, preserve the URL so the draft can be repaired later.
    async def unavailable(*args):
        return None

    monkeypatch.setattr("app.modules.studio.article_assets.fetch_image", unavailable)
    with contextmanager(app.dependency_overrides[get_db])() as db:
        event = Material(url="https://aihot.news/items/event", title="事件", source_name="AIHOT")
        db.add(event)
        db.commit()
        path = f"/api/v1/sources/materials/{event.id}"

    async def read(path):
        if path == "/items/event":
            return "/story/12345678-abcd-abcd-abcd-123456789abc"
        if path.startswith("/api/v1/agent/stories/"):
            return """事件：测试
2 篇报道 · 2 个信源
报道时间线
1. 12-15 12:32 · 甲社 · [甲](https://aihot.news/items/a)
2. 12-15 11:10 · 乙社 · [乙](https://aihot.news/items/b)"""
        key = path.rsplit("/", 1)[1]
        return f"""<meta name="description" content="摘要">
        <a href="https://example.org/{key}">原文</a>
        <img src="data:image/png;base64,AAAA">
        <img src="/api/img-proxy?u=https://example.org/icon.png" width="16">
        <img src="/api/img-proxy?u=https://127.0.0.1/x.png">
        <img src="/api/img-proxy?u=javascript:alert(1)">
        <img src="/api/img-proxy?u=https%3A%2F%2Fcdn.example.org%2F{key}.png&amp;exp=1" alt="界面">
        <img src="/api/img-proxy?u=https://cdn.example.org/{key}.png&amp;exp=2">
        <img src="/api/img-proxy?u=https://cdn.example.org/other.jpg">"""

    monkeypatch.setattr(stories, "_read", read)
    images = client.get("/api/v1/sources/reports/a").json()["data"]["images"]
    assert len(images) == 2
    assert images[0]["alt"] == "界面"
    assert images[0]["url"] == "https://cdn.example.org/a.png"
    assert images[0]["thumbnail"].startswith("https://aihot.news/api/img-proxy?")
    reports = client.post(path + "/reports", json=["b", "a"]).json()["data"]
    ids = [r["id"] for r in reports]
    generate = "/api/v1/studio/generate"
    payload = {"topic_id": 1, "template_id": 1, "material_ids": ids}
    plain = client.post(generate, json=payload).json()["data"]
    for draft in plain["draft_variants"]:
        assert "![](https://cdn.example.org/" in draft["content_markdown"]
        assert "[1]" not in draft["content_markdown"]
        assert 1 <= draft["content_markdown"].count("![](") <= 3
    payload["report_image_ids"] = [images[0]["id"]] * 2
    assert client.post(generate, json={**payload, "material_ids": ids[:1]}).status_code == 409
    invalid = {**payload, "report_image_ids": [images[0]["url"]]}
    assert client.post(generate, json=invalid).status_code == 422
    article = client.post(generate, json=payload).json()["data"]
    assert len(article["draft_variants"]) == 2
    for variant in article["draft_variants"]:
        body = variant["content_markdown"]
        assert body.count(images[0]["url"]) == 1
        assert "图源" not in body and "[2]" not in body and "参考素材溯源" not in body
        assert "other.jpg" not in body and "b.png" not in body and "img-proxy" not in body
    base = f"/api/v1/studio/articles/{article['id']}"
    gallery = client.get(base + "/report-images").json()["data"]
    assert len(gallery) == 3  # other.jpg occurs in both reports
    assert {img["source"] for img in gallery} == {"甲社", "乙社"}
    assert {img["url"] for img in gallery} == {
        "https://cdn.example.org/a.png", "https://cdn.example.org/b.png",
        "https://cdn.example.org/other.jpg",
    }
    assert next(img for img in gallery if img["url"] == images[0]["url"])["alt"] == "界面"
    assert client.get("/api/v1/studio/articles/99999/report-images").status_code == 404
    switched = client.post(base + "/select-variant", json={"variant_id": "var_2"}).json()["data"]
    assert images[0]["url"] in switched["content_markdown"]
    html = client.post(base + "/export-wechat").json()["data"]["html"]
    assert '<img src="https://cdn.example.org/a.png"' in html and "图源" not in html
    assert "参考来源" not in html and "[1]" not in html
    replacement = switched["content_markdown"].replace(images[0]["url"], images[1]["url"])
    # Preview auto-save updates only this variant's Markdown. An older tab cannot
    # accidentally apply edits to a different variant after the selection changes.
    stale = {"content_markdown": replacement, "expected_updated_at": article["updated_at"]}
    assert client.put(base, json=stale).status_code == 409
    update = {"content_markdown": replacement, "expected_updated_at": switched["updated_at"]}
    edited = client.put(base, json=update).json()["data"]
    assert edited["title"] == switched["title"] and edited["status"] == switched["status"]
    assert client.put(base, json={**update, "content_markdown": "过期编辑"}).status_code == 409
    assert client.post(base + "/select-variant", json={
        "variant_id": "var_1", "expected_updated_at": switched["updated_at"]
    }).status_code == 409
    assert edited["draft_variants"][1]["content_markdown"] == replacement
    assert edited["draft_variants"][0]["content_markdown"] == article["content_markdown"]
    deleted = replacement.replace(f"![]({images[1]['url']})", "")
    assert client.put(base, json={"content_markdown": deleted}).status_code == 200
    assert "<img " not in client.post(base + "/export-wechat").json()["data"]["html"]
    assert client.get(base + "/report-images").json()["data"] == gallery
    payload["report_image_ids"] = [images[1]["id"]]
    rewritten = client.post(base + "/regenerate", json=payload).json()["data"]
    assert images[1]["url"] in rewritten["content_markdown"]
    assert images[0]["url"] not in rewritten["content_markdown"]

    # A saved draft can have URL-only legacy records. Never offer stale or unrelated images.
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.get(ReportImages, ids[0]).report_url = "https://example.org/changed"
        db.get(ReportImages, ids[1]).images = {images[0]["id"]: images[0]["url"]}
        db.commit()
    assert client.get(base + "/report-images").json()["data"] == [
        {"url": images[0]["url"], "alt": "", "source": "甲社", "title": "甲"}
    ]


def test_manual_images_follow_cited_paragraphs_and_hide_sources():
    text = "# 标题\n\n介绍\n\n第一段[2]\n\n第二段[2]\n\n## 参考来源\n\n[2] 资料"
    images = [ReportImage(7, "", f"https://example.org/{i}.png") for i in (1, 2)]
    body = insert_images(text, [{"material_id": 7, "ref_index": 2}], images)
    assert body.index("第一段") < body.index("1.png") < body.index("第二段") < body.index("2.png")
    assert "[2]" not in body and "参考来源" not in body
    assert "1.png" in insert_images(text, [], images[:1])


def test_vision_uses_only_picks_once_and_honors_each_variant(client, monkeypatch):
    async def unavailable(*args):
        return None

    monkeypatch.setattr("app.modules.studio.article_assets.fetch_image", unavailable)
    monkeypatch.setattr(service, "get_llm_client", llm.get_llm_client)
    with contextmanager(app.dependency_overrides[get_db])() as db:
        report = Material(url="https://example.org/story", title="新闻", source_name="示例",
                          tags=["AIHOT 报道"], content="实测数据与新版界面")
        db.add(report)
        db.flush()
        mid = report.id
        db.add(ReportImages(material_id=mid, report_url=report.url, images={
            k * 64: {"url": f"https://example.org/{k}.png",
                     "thumbnail": f"https://aihot.news/api/img-proxy?u={k}"}
            for k in "abc"
        }))
        db.commit()

    downloads, requests = [], []
    reject = False

    async def send(self, request):
        if request.method == "GET":
            assert "authorization" not in request.headers
            downloads.append(request.url.params["u"])
            if request.url.params["u"] == "b":
                return httpx.Response(403)
            return httpx.Response(200, content=b"\x89PNG\r\n\x1a\n")
        messages = json.loads(request.content)["messages"]
        requests.append(messages)
        if reject:
            return httpx.Response(400)
        content = messages[-1]["content"]
        text = content if isinstance(content, str) else content[0]["text"]
        slot = json.loads(text)["variant_id"]
        a, b = "{{CF_IMAGE_1}}", "{{CF_IMAGE_2}}"
        if slot == "var_2":
            a, b = b, a
        body = f"{slot} 开头[1]\n\n{a}\n\n第二段\n\n{b}\n\n结尾"
        if isinstance(content, str):
            body = "无选图"
        draft = {"title_options": ["测试"], "outline": ["要点"], "content_markdown": body}
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(draft)}}]})

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **kw: [
        (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("1.1.1.1", 443))
    ])
    assert client.patch("/api/v1/settings/models", json={"writing": {
        "base_url": "https://writer.example/v1", "model": "vision", "api_key": "test"
    }}).is_success
    payload = {"topic_id": 1, "template_id": 1, "material_ids": [mid],
               "report_image_ids": [k * 64 for k in "aab"]}
    result = client.post("/api/v1/studio/generate", json=payload)
    assert result.is_success, result.text
    article = result.json()["data"]
    assert len(requests) == len(article["draft_variants"]) == 2
    assert sorted(downloads) == ["a", "b"]
    for messages, draft in zip(requests, article["draft_variants"], strict=True):
        assert "原图排版" in messages[0]["content"]
        parts = messages[1]["content"]
        assert len(parts) == 5 and "{{CF_IMAGE_1}}" in parts[1]["text"]
        assert parts[2]["image_url"]["url"].startswith("data:image/png;base64,")
        assert parts[4]["image_url"]["url"] == "https://example.org/b.png"
        body = draft["content_markdown"]
        assert draft["fallback_image_count"] == 0 and "CF_IMAGE" not in body
        first, second = ("b.png", "a.png") if draft["id"] == "var_2" else ("a.png", "b.png")
        assert body.index(first) < body.index("第二段") < body.index(second)
        assert "c.png" not in body and "data:image" not in body
    path = f"/api/v1/studio/articles/{article['id']}/regenerate"
    payload["variant_count"] = 1
    reject = True
    failed = client.post(path, json=payload)
    assert failed.status_code == 502 and "图片输入" in failed.text and len(requests) == 3
    reject = False
    assert client.post(path, json=payload).is_success
    assert len(requests[-1][1]["content"]) == 5
    downloads.clear()
    assert client.post(path, json={**payload, "report_image_ids": []}).is_success
    assert not downloads and isinstance(requests[-1][1]["content"], str)


def test_missing_and_duplicate_image_positions():
    images = [ReportImage(1, "", f"https://example.org/{n}.png") for n in (1, 2)]
    body, missing = layout_selected_images(
        "开头\n\n{{CF_IMAGE_2}}\n\n第二段\n\n{{CF_IMAGE_2}}\n{{CF_IMAGE_99}}\n"
        "![编造](https://unselected.example/fake.png)\n\n结尾", [], images,
    )
    assert missing == 1 and "CF_IMAGE" not in body and "fake.png" not in body
    assert body.index("开头") < body.index("2.png") < body.index("第二段")
    assert all(body.count(image.url) == 1 for image in images)


def test_auto_matches_each_variant_by_image_description_and_filters_unrelated_art():
    charts = ReportImage(7, "新品", "https://example.org/chart.png", "性能对比")
    panel = ReportImage(7, "新品", "https://example.org/panel.png", "操作界面")
    unrelated = ReportImage(8, "东京", "https://example.org/other.png", "风景")
    logo = ReportImage(7, "新品", "https://example.org/logo.png", "性能对比")
    images = [logo, unrelated, panel, charts]
    for a, b in [(charts, panel), (panel, charts)]:
        text = f"{a.alt}[1]。\n\n过渡段落\n\n{b.alt}[1]。\n\n没有相关图片的段落"
        result = insert_images(text, [{"material_id": 7, "ref_index": 1}], images, automatic=True)
        assert result.count("![](") == 2
        assert result.index(a.alt) < result.index(a.url) < result.index(b.alt) < result.index(b.url)
        assert "[1]" not in result and "logo.png" not in result and "other.png" not in result


def test_source_free_copy_keeps_markdown_and_code_without_images():
    original = "正文 [1][2]。见 [3](https://example.org) 和 `[4]`。\n\n~~~\nitems[1]\n## 来源\n~~~"
    text = original + "\n\n---\n\n### 参考素材溯源\n[1] 资料"
    assert insert_images(text, [], []) == original.replace(" [1][2]", "")
    assert insert_images("正文[1]。\n\n参考来源：\n[1] 资料", [], []) == "正文。"


def test_select_all_reports_and_reuse_recent_briefs(client, monkeypatch):
    with contextmanager(app.dependency_overrides[get_db])() as db:
        event = Material(url="https://aihot.news/items/multi", title="事件", source_name="AIHOT")
        db.add(event)
        db.commit()
        base = f"/api/v1/sources/materials/{event.id}"

    calls = []
    keys = [f"report{i}" for i in range(1, 51)]

    async def read(path):
        calls.append(path)
        if path == "/items/multi":
            return "/story/12345678-abcd-abcd-abcd-123456789abc"
        if path.startswith("/api/v1/agent/stories/"):
            return "事件：测试\n50 篇报道 · 50 个信源\n报道时间线\n" + "\n".join(
                f"{i}. 12-15 09:10 · 媒体{i} · [报道{i}](https://aihot.news/items/{key})"
                for i, key in enumerate(keys, 1)
            )
        return '<meta name="description" content="媒体摘要">'

    monkeypatch.setattr(stories, "_read", read)
    for suffix in ("", "", "?refresh=true"):
        response = client.get(base + "/story" + suffix)
        assert response.status_code == 200
        cache = response.headers["cache-control"]
        assert cache == "no-store" if suffix else cache == "private, no-cache"
    assert calls.count("/items/multi") == 2
    first = client.get("/api/v1/sources/reports/report1")
    assert first.status_code == 200 and first.headers["cache-control"] == "private, no-cache"
    responses = [client.post(base + "/reports", json=keys).json()["data"] for _ in range(2)]
    assert [r["source_name"] for r in responses[0]] == [f"媒体{i}" for i in range(1, 51)]
    assert [r["id"] for r in responses[0]] == [r["id"] for r in responses[1]]
    assert calls.count("/items/report1") == calls.count("/items/report50") == 1
    assert calls.count("/items/multi") == 2  # Drafting reuses the just refreshed timeline.


def test_simultaneous_briefs_share_requests_and_errors_can_retry(monkeypatch):
    calls = []

    async def read(path):
        calls.append(path)
        await asyncio.sleep(0)
        return "" if len(calls) == 1 else '<meta name="description" content="摘要">'

    async def run():
        with pytest.raises(stories.HTTPException):
            await stories.brief("one")
        results = await asyncio.gather(stories.brief("one"), stories.brief("one"))
        assert results[0] == results[1]

    monkeypatch.setattr(stories, "_read", read)
    asyncio.run(run())
    assert len(calls) == 2


def test_aihot_connections_shared_until_shutdown(monkeypatch):
    clients = []

    async def fetch(url, **options):
        clients.append(options["shared_client"])
        return url, "text/html", '<meta name="description" content="摘要">', {}

    async def run():
        async with stories.report_connections():
            await asyncio.gather(stories.brief("one"), stories.brief("two"))
            assert clients[0] is clients[1] and not clients[0].is_closed
        assert clients[0].is_closed
        assert asyncio.get_running_loop() not in stories._clients

    monkeypatch.setattr(stories, "_safe_http_get", fetch)
    asyncio.run(run())
