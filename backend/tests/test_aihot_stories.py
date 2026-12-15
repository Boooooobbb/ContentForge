from contextlib import contextmanager

from app.core.database import get_db
from app.core.models import Material
from app.main import app
from app.modules.sources import stories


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
    for keys in ([], ["a"] * 9):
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
