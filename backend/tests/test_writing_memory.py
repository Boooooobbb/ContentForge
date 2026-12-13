"""Integration coverage for selected draft -> publication -> next draft."""

from app.core.config import settings
from app.core.prompts import build_variant_prompt
from app.core.writing_memory import RULES, analyze

BASE = "/api/v1"
PROFILE = "a" * 32


def ok(response):
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_publication_memory(client, monkeypatch):
    monkeypatch.setattr(settings, "LLM_MODE", "mock")
    ctx = ok(client.get(f"{BASE}/studio/context"))
    params = {
        "topic_id": ctx["topic"]["id"],
        "template_id": ctx["recommended_template_id"],
        "memory_id": PROFILE,
        "material_ids": [ctx["available_materials"][0]["id"]],
    }
    summary_url = f"{BASE}/articles/writing-memory/{params['template_id']}"

    def generate():
        return ok(client.post(f"{BASE}/studio/generate", json=params))

    def summary(profile=PROFILE):
        return ok(client.post(summary_url, json={"memory_id": profile}))

    for i in range(3):
        article = generate()
        path = f"{BASE}/studio/articles/{article['id']}"
        if i == 1:
            article = ok(client.post(path + "/regenerate", json=params))
        chosen = article["draft_variants"][1]
        ok(client.post(path + "/select-variant", json={"variant_id": chosen["id"]}))
        body = "你遇到过选题瓶颈吗？\n\n" + chosen["content_markdown"]
        ok(client.put(path, json={"content_markdown": body, "status": "ready"}))
        assert summary()["samples"] == i
        url = f"{BASE}/articles/{article['id']}/publish"
        payload = {
            "status": "published",
            "publish_url": f"https://example.org/{i}",
            "learn_style": True,
            "memory_id": PROFILE,
        }
        if i == 2:
            payload.update(final_body=body + "\n\n下次试试只选一条。", final_title="新标题")
        final = ok(client.patch(url, json=payload))["writing_report"]
        assert final["variant"] == chosen["id"]
        assert final["generation"] == article["generation_count"]
        assert final["changes"]["before_length"] == len(chosen["content_markdown"])
        assert RULES["question"] in final["signals"]
        assert ok(client.patch(url, json={"review_note": "复盘"}))["writing_report"] == final
        assert summary()["samples"] == i + 1
        assert any(r["active"] for r in summary()["rules"]) == (i == 2)

    assert summary("b" * 32)["rules"] == []
    assert "对你意味着什么？" in generate()["content_markdown"]
    assert "选题瓶颈" not in generate()["content_markdown"]
    assert ok(client.get(url.replace("/publish", "/final")))["final"]["title"] == "新标题"
    ok(client.patch(url, json={"memory_id": PROFILE, "learn_style": False}))
    assert summary()["samples"] == 2
    assert "对你意味着什么？" not in generate()["content_markdown"]


def test_factual_changes_and_ai_rewrites():
    orig = {"title": "发布记录", "content_markdown": "用了 90 分钟。[1]\n\n继续记录。"}
    body = "用了 15 分钟。[2]\n\n继续记录。"
    assert analyze(orig, orig["title"], body, [])[0] == []
    edits = [{"before": "继续记录。", "after": "明天试试新的工具。"}]
    assert (
        analyze(orig, orig["title"], body.replace("继续记录。", edits[0]["after"]), edits)[0] == []
    )
    prompt = build_variant_prompt(
        0, {"title": "新话题"}, [], {"writing_memory": {"reader": RULES["reader"]}}
    )
    assert RULES["reader"] in prompt.user_prompt
