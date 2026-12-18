"""Confirmed copies stay independent of the editable workspace and personal preferences."""

from contextlib import contextmanager

from app.core.database import get_db
from app.core.models import FinalSnapshot
from app.core.prompts import build_variant_prompt
from app.main import app

BASE = "/api/v1"


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_selected_draft_and_external_publication(client):
    ctx = ok(client.get(f"{BASE}/studio/context"))
    params = {
        "topic_id": ctx["topic"]["id"],
        "template_id": ctx["recommended_template_id"],
        "material_ids": [ctx["available_materials"][0]["id"]],
    }
    article = ok(client.post(f"{BASE}/studio/generate", json=params))
    path = f"{BASE}/studio/articles/{article['id']}"
    article = ok(client.post(path + "/regenerate", json=params))
    chosen = article["draft_variants"][1]
    ok(client.post(path + "/select-variant", json={"variant_id": chosen["id"]}))
    body = "你遇到过选题瓶颈吗？\n\n" + chosen["content_markdown"]
    ok(client.put(path, json={"content_markdown": body, "status": "ready"}))
    url = f"{BASE}/articles/{article['id']}"
    payload = {
        "status": "published",
        "publish_url": "https://example.org/published",
        "final_body": body + "\n\n下次试试只选一条。",
        "final_title": "新标题",
        # An older open browser tab may still send these fields.
        "learn_style": True,
        "memory_id": "a" * 32,
    }
    assert "writing_report" not in ok(client.patch(url + "/publish", json=payload))
    snapshot = ok(client.get(url + "/final"))
    assert snapshot["original"]["content_markdown"] == chosen["content_markdown"]
    final = snapshot["final"]
    assert final["variant"] == chosen["id"]
    assert final["generation"] == article["generation_count"]
    assert final["title"] == "新标题" and final["body"] == payload["final_body"]
    assert final["changes"]["before_length"] == len(chosen["content_markdown"])
    assert final["changes"]["added_lines"] == 2 and final["changes"]["title_changed"]
    assert not {"learning", "signals"}.intersection(final)
    with contextmanager(app.dependency_overrides[get_db])() as db:
        saved = db.get(FinalSnapshot, article["id"])
        assert saved.profile is None and saved.signals == []
    ok(client.patch(url + "/publish", json={"review_note": "复盘"}))
    assert ok(client.get(url + "/final"))["final"] == final
    ok(client.patch(url + "/publish", json={"use_workspace": True}))
    assert ok(client.get(url + "/final"))["final"]["body"] == body


def test_personal_preferences_are_retired(client):
    assert client.post(f"{BASE}/articles/writing-memory/1", json={}).status_code == 404
    schemas = client.get("/openapi.json").json()["components"]["schemas"]
    for name in ("StudioGenerateRequest", "StudioRegenerateRequest", "ArticlePublishRequest"):
        assert not {"memory_id", "learn_style"}.intersection(schemas[name]["properties"])
    prompt = build_variant_prompt(
        0, {"title": "新话题"}, [], {"writing_memory": {"reader": "过期的个人偏好"}}
    )
    assert "过期的个人偏好" not in prompt.user_prompt
