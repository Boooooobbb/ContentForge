import asyncio
from contextlib import contextmanager

import pytest

from app.core.database import get_db
from app.core.models import Material
from app.main import app
from app.modules.sources import stories
from app.modules.studio.report_images import insert_images


@pytest.fixture(autouse=True)
def isolated_cache():
    stories._cache.clear()
    yield
    stories._cache.clear()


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
    assert "cdn.example.org" not in plain["content_markdown"]
    payload["report_image_ids"] = [images[0]["id"]] * 2
    assert client.post(generate, json={**payload, "material_ids": ids[:1]}).status_code == 409
    invalid = {**payload, "report_image_ids": [images[0]["url"]]}
    assert client.post(generate, json=invalid).status_code == 422
    article = client.post(generate, json=payload).json()["data"]
    assert len(article["draft_variants"]) == 3
    for variant in article["draft_variants"]:
        body = variant["content_markdown"]
        assert body.count(images[0]["url"]) == 1
        assert "图源：甲社（来源 2）" in body
        assert "other.jpg" not in body and "b.png" not in body and "img-proxy" not in body
    base = f"/api/v1/studio/articles/{article['id']}"
    switched = client.post(base + "/select-variant", json={"variant_id": "var_2"}).json()["data"]
    assert images[0]["url"] in switched["content_markdown"]
    html = client.post(base + "/export-wechat").json()["data"]["html"]
    assert '<img src="https://cdn.example.org/a.png"' in html and "图源：甲社" in html
    payload["report_image_ids"] = [images[1]["id"]]
    rewritten = client.post(base + "/regenerate", json=payload).json()["data"]
    assert images[1]["url"] in rewritten["content_markdown"]
    assert images[0]["url"] not in rewritten["content_markdown"]


def test_place_images_after_cited_paragraphs_and_before_reference_list():
    source = Material(id=7, source_name="一手信源")
    text = "# 标题\n\n介绍\n\n第一段[2]\n\n第二段[2]\n\n## 参考来源\n\n[2] 资料"
    images = [(source, "https://example.org/1.png"), (source, "https://example.org/2.png")]
    body = insert_images(text, [{"material_id": 7, "ref_index": 2}], images)
    assert body.index("第一段") < body.index("1.png") < body.index("第二段")
    assert body.index("第二段") < body.index("2.png") < body.index("## 参考来源")
    fallback = insert_images(text, [], images[:1])
    assert fallback.index("第二段") < fallback.index("1.png") < fallback.index("## 参考来源")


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
        assert client.get(base + "/story" + suffix).status_code == 200
    assert calls.count("/items/multi") == 2
    assert client.get("/api/v1/sources/reports/report1").status_code == 200
    responses = [client.post(base + "/reports", json=keys).json()["data"] for _ in range(2)]
    assert [r["source_name"] for r in responses[0]] == [f"媒体{i}" for i in range(1, 51)]
    assert [r["id"] for r in responses[0]] == [r["id"] for r in responses[1]]
    assert calls.count("/items/report1") == calls.count("/items/report50") == 1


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
