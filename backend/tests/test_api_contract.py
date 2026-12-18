"""Comprehensive API contract and end-to-end closed-loop tests for ContentForge."""

from __future__ import annotations

from contextlib import contextmanager

from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.models import Article, DraftSnapshot, FinalSnapshot, RuntimeKV
from app.main import app
from app.modules.sources.service import _parse_feed_xml


def _assert_ok(resp, expected_status: int = 200):
    assert resp.status_code == expected_status, resp.text
    body = resp.json()
    assert body["code"] == 0
    assert body["message"] == "ok"
    return body["data"]


def test_health_endpoint(client: TestClient) -> None:
    data = _assert_ok(client.get("/api/v1/health"))
    assert data["status"] == "ok"
    assert set(data["modules"]) == {"sources", "topics", "templates", "studio", "articles"}


def test_retired_article_states_are_visible_as_drafts(client: TestClient) -> None:
    with contextmanager(app.dependency_overrides[get_db])() as db:
        legacy = [Article(title=status, status=status, content_markdown="原文")
                  for status in ("in_review", "ready")]
        db.add_all(legacy)
        db.commit()
        ids = {row.id: row.status for row in legacy}

    path = "/api/v1/articles"
    for query in ("", "?status=draft"):
        items = _assert_ok(client.get(path + query))["items"]
        assert {a["id"] for a in items if a["status"] == "draft"} >= ids.keys()
        assert all(a["status"] in {"draft", "published"} for a in items)
    published = _assert_ok(client.get(path + "?status=published"))["items"]
    assert published and all(a["status"] == "published" and a["id"] not in ids for a in published)
    for article_id, retired in ids.items():
        data = _assert_ok(client.get(f"/api/v1/studio/context?article_id={article_id}"))["article"]
        assert data["status"] == "draft" and data["content_markdown"] == "原文"
        assert client.get(path, params={"status": retired}).status_code == 400
        assert client.patch(f"{path}/{article_id}/publish", json={"status": retired}).status_code == 422
        assert client.put(f"/api/v1/studio/articles/{article_id}", json={"status": retired}).status_code == 422


def test_rss_and_atom_xml_parser() -> None:
    rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <rss version="2.0">
      <channel>
        <title>Demo RSS</title>
        <item>
          <title>AI Agent 工作流最佳实践</title>
          <link>https://example.org/rss-item-1</link>
          <description>&lt;p&gt;核心摘要内容&lt;/p&gt;</description>
          <pubDate>Tue, 02 Dec 2026 08:00:00 GMT</pubDate>
          <category>AI</category>
        </item>
      </channel>
    </rss>"""
    rss_items = _parse_feed_xml(rss_xml)
    assert len(rss_items) == 1
    assert rss_items[0]["title"] == "AI Agent 工作流最佳实践"
    assert rss_items[0]["url"] == "https://example.org/rss-item-1"
    assert rss_items[0]["summary"] == "核心摘要内容"
    assert rss_items[0]["tags"] == ["AI"]

    atom_xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns="http://www.w3.org/2005/Atom">
      <title>Demo Atom</title>
      <entry>
        <title>开源效率工具实测</title>
        <link rel="alternate" href="https://example.org/atom-item-1"/>
        <summary>Atom 摘要测试</summary>
        <updated>2026-12-02T09:00:00Z</updated>
        <category term="开源"/>
      </entry>
    </feed>"""
    atom_items = _parse_feed_xml(atom_xml)
    assert len(atom_items) == 1
    assert atom_items[0]["title"] == "开源效率工具实测"
    assert atom_items[0]["url"] == "https://example.org/atom-item-1"
    assert atom_items[0]["tags"] == ["开源"]


def test_module1_sources_crud_fetch_dedup_and_manual(client: TestClient) -> None:
    # List seeded sources
    sources = _assert_ok(client.get("/api/v1/sources"))
    assert len(sources) >= 5

    # Create source
    created = _assert_ok(
        client.post(
            "/api/v1/sources",
            json={
                "name": "测试 AI 效率 RSS",
                "source_type": "rss",
                "url": "https://fixture.example.org/test-ai-feed",
                "fetch_interval_minutes": 120,
                "tags": ["AI", "效率工具"],
                "ip_topic": "AI 提效实战派",
                "weight": 8,
            },
        )
    )
    source_id = created["id"]
    assert created["is_active"] is True

    # Update source
    updated = _assert_ok(
        client.put(
            f"/api/v1/sources/{source_id}",
            json={"name": "测试 AI 效率 RSS (更新)", "weight": 9},
        )
    )
    assert updated["name"] == "测试 AI 效率 RSS (更新)"
    assert updated["weight"] == 9

    # Toggle source off and back on
    toggled_off = _assert_ok(client.patch(f"/api/v1/sources/{source_id}/toggle"))
    assert toggled_off["is_active"] is False
    toggled_on = _assert_ok(client.patch(f"/api/v1/sources/{source_id}/toggle"))
    assert toggled_on["is_active"] is True

    # First fetch inserts fixture items; second fetch deduplicates them
    first_fetch = _assert_ok(client.post(f"/api/v1/sources/{source_id}/fetch"))
    assert first_fetch["source_id"] == source_id
    assert first_fetch["fetched_count"] >= 2
    assert first_fetch["inserted_count"] == first_fetch["fetched_count"]
    assert first_fetch["deduplicated_count"] == 0

    second_fetch = _assert_ok(client.post(f"/api/v1/sources/{source_id}/fetch"))
    assert second_fetch["inserted_count"] == 0
    assert second_fetch["deduplicated_count"] == second_fetch["fetched_count"]

    # Fetch-all across active RSS sources
    fetch_all = _assert_ok(client.post("/api/v1/sources/fetch-all"))
    assert fetch_all["sources_processed"] >= 1
    assert fetch_all["fetched_count"] >= 2

    # List materials with query filter
    filtered_mats = _assert_ok(
        client.get("/api/v1/sources/materials", params={"source_id": source_id})
    )
    assert len(filtered_mats) >= 2
    search_mats = _assert_ok(client.get("/api/v1/sources/materials", params={"q": "Agent"}))
    assert len(search_mats) >= 1

    # Manual material entry (pool only + dedup check)
    manual_only = _assert_ok(
        client.post(
            "/api/v1/sources/materials/manual",
            json={
                "title": "手动录入测试素材：结构化写作中台实操记录",
                "url": "https://example.org/manual-note-1",
                "content": "这是手动粘贴的原始正文，用于验证非 RSS 渠道兜底录入与去重能力。",
                "tags": ["工作流"],
                "create_topic_directly": False,
            },
        )
    )
    assert manual_only["created_topic_id"] is None
    assert manual_only["deduplicated"] is False

    # Near-duplicate title should trigger similarity dedup
    manual_dup = _assert_ok(
        client.post(
            "/api/v1/sources/materials/manual",
            json={
                "title": "手动录入测试素材：结构化写作中台实操记录！",
                "url": "",
                "content": "重复内容",
                "create_topic_directly": True,
            },
        )
    )
    assert manual_dup["deduplicated"] is True
    assert manual_dup["created_topic_id"] is not None

    # Verify created manual topic exists
    jump_topic = _assert_ok(client.get(f"/api/v1/topics/{manual_dup['created_topic_id']}"))
    assert jump_topic["is_manual"] is True
    assert jump_topic["status"] == "selected"
    assert len(jump_topic["materials"]) == 1

    # Delete test source
    deleted = _assert_ok(client.delete(f"/api/v1/sources/{source_id}"))
    assert deleted["deleted"] is True
    assert client.delete(f"/api/v1/sources/{source_id}").status_code == 404


def test_module2_topics_cluster_manual_patch_and_merge(client: TestClient) -> None:
    topics = _assert_ok(client.get("/api/v1/topics"))
    assert len(topics) >= 4
    # Sorted by heat_score desc
    heats = [t["heat_score"] for t in topics]
    assert heats == sorted(heats, reverse=True)
    assert len(topics[0]["materials"]) >= 1
    assert topics[0]["recommended_template_name"] is not None

    # No synced AIHOT ranks: never substitute samples, old topics or manual entries.
    assert _assert_ok(client.post("/api/v1/topics/cluster")) == []

    # Manual jump-queue topic
    manual_topic = _assert_ok(
        client.post(
            "/api/v1/topics/manual",
            json={
                "title": "突发热点：国产开源 Agent 框架发布轻量工作流引擎",
                "url": "https://example.org/breaking-agent-workflow",
                "content": "新版本支持本地 SQLite 与结构化输出校验，实测开发效率提升 2 倍。",
                "one_line_summary": "轻量开源工作流引擎发布，适合个人 AI 提效中台直接落地。",
                "why_worth_writing": "强时效突发热点，高度契合本 IP 定位。",
            },
        )
    )
    assert manual_topic["is_manual"] is True
    assert manual_topic["status"] == "selected"
    assert len(manual_topic["materials"]) == 1

    # Light edit via PATCH
    patched = _assert_ok(
        client.patch(
            f"/api/v1/topics/{manual_topic['id']}",
            json={
                "status": "starred",
                "one_line_summary": "微调后的简报一句话摘要",
            },
        )
    )
    assert patched["status"] == "starred"
    assert patched["one_line_summary"] == "微调后的简报一句话摘要"

    # Merge two topics
    target_topic = topics[0]
    source_topic = manual_topic
    merged = _assert_ok(
        client.post(
            "/api/v1/topics/merge",
            json={
                "source_topic_id": source_topic["id"],
                "target_topic_id": target_topic["id"],
                "merged_title": f"{target_topic['title']} + 合并热点",
            },
        )
    )
    assert source_topic["id"] in merged["merged_from_ids"]
    assert merged["source_count"] >= len(target_topic["materials"]) + 1

    # Source topic should now be ignored
    source_after = _assert_ok(client.get(f"/api/v1/topics/{source_topic['id']}"))
    assert source_after["status"] == "ignored"

    # Self-merge rejected with 400
    bad_merge = client.post(
        "/api/v1/topics/merge",
        json={"source_topic_id": target_topic["id"], "target_topic_id": target_topic["id"]},
    )
    assert bad_merge.status_code == 400


def test_module3_templates_extract_calibrate_trial_and_status(client: TestClient) -> None:
    all_templates = _assert_ok(client.get("/api/v1/templates"))
    assert len(all_templates) >= 5

    active_only = _assert_ok(client.get("/api/v1/templates", params={"status": "active"}))
    assert all(t["status"] == "active" for t in active_only)

    # Reverse-extract skeleton from 2 benchmark posts
    extracted = _assert_ok(
        client.post(
            "/api/v1/templates/extract",
            json={
                "category": "deep_dive",
                "sample_articles": [
                    "1. 为什么多数团队做 AI 日更半途而废？本质上是把灵感和结构混在一起。\n2. 拆解三段式固定工作流...",
                    "为什么你越折腾提示词产出越差？今天拆透「骨皮分离」的底层设计，附 3 条实操清单。",
                ],
                "highlight_note": "开头反常识痛点很抓人，中段编号递进清晰",
            },
        )
    )
    assert extracted["category"] == "deep_dive"
    assert len(extracted["title_formulas"]) >= 2
    assert len(extracted["argument_slots"]) >= 2
    assert extracted["extraction_rationale"]
    assert extracted["tone_style"]
    assert isinstance(extracted["forbidden_words"], list)

    # Save calibrated template (defaults to draft_pending)
    created_tpl = _assert_ok(
        client.post(
            "/api/v1/templates",
            json={
                "name": "实测提炼 · 骨皮分离深度拆解模板",
                "category": extracted["category"],
                "title_formulas": extracted["title_formulas"],
                "opening_hook": extracted["opening_hook"],
                "argument_slots": extracted["argument_slots"],
                "case_citation_rules": extracted["case_citation_rules"],
                "ending_action": extracted["ending_action"],
                "tone_style": "克制、务实、讲清每一步实操细节",
                "forbidden_words": ["震惊", "颠覆"],
                "case_preferences": extracted["case_preferences"],
                "extraction_rationale": extracted["extraction_rationale"],
            },
        )
    )
    tpl_id = created_tpl["id"]
    assert created_tpl["status"] == "draft_pending"

    # Run trial preview against a historical topic
    topics = _assert_ok(client.get("/api/v1/topics"))
    preview = _assert_ok(
        client.post(
            f"/api/v1/templates/{tpl_id}/trial-preview",
            json={"topic_id": topics[0]["id"]},
        )
    )
    assert preview["preview_title"]
    assert len(preview["preview_outline"]) >= 3
    assert preview["preview_opening"]
    assert preview["alignment_note"]

    # Activate -> Disable -> Delete
    activated = _assert_ok(
        client.patch(f"/api/v1/templates/{tpl_id}/status", json={"status": "active"})
    )
    assert activated["status"] == "active"

    updated = _assert_ok(
        client.put(f"/api/v1/templates/{tpl_id}", json={"ending_action": "文末引导评论区互动"})
    )
    assert updated["ending_action"] == "文末引导评论区互动"

    disabled = _assert_ok(
        client.patch(f"/api/v1/templates/{tpl_id}/status", json={"status": "disabled"})
    )
    assert disabled["status"] == "disabled"

    deleted = _assert_ok(client.delete(f"/api/v1/templates/{tpl_id}"))
    assert deleted["deleted"] is True


def test_module4_studio_and_module5_articles_closed_loop(client: TestClient) -> None:
    # 1. Source -> Manual Material -> Jump-queue Topic
    manual_res = _assert_ok(
        client.post(
            "/api/v1/sources/materials/manual",
            json={
                "title": "端到端闭环素材：AI 图文工作台如何做到 25 分钟精修出稿",
                "url": "https://example.org/e2e-closed-loop-source",
                "content": (
                    "一线实战团队通过模板库沉淀 4 类固定骨架，在成稿工作台强制绑定原始素材编号，"
                    "并在周度轻量复盘中只看发布链接与自评，成功连续 8 周稳定输出 5 篇以上公众号长文。"
                ),
                "tags": ["AI", "工作流", "效率工具"],
                "create_topic_directly": True,
            },
        )
    )
    topic_id = manual_res["created_topic_id"]
    material_id = manual_res["material"]["id"]

    # 2. Extract -> Create draft_pending -> Verify studio rejects non-active template -> Activate
    extracted = _assert_ok(
        client.post(
            "/api/v1/templates/extract",
            json={
                "category": "quick_comment",
                "sample_articles": ["这是一篇快讯速评标杆文：先交代事实，再给原因，最后落到 2 条行动建议。"],
            },
        )
    )
    new_tpl = _assert_ok(
        client.post(
            "/api/v1/templates",
            json={
                "name": "E2E 闭环验证快讯模板",
                "category": "quick_comment",
                "title_formulas": extracted["title_formulas"],
                "opening_hook": extracted["opening_hook"],
                "argument_slots": extracted["argument_slots"],
                "case_citation_rules": extracted["case_citation_rules"],
                "ending_action": extracted["ending_action"],
                "tone_style": extracted["tone_style"],
                "forbidden_words": extracted["forbidden_words"],
                "case_preferences": extracted["case_preferences"],
                "extraction_rationale": extracted["extraction_rationale"],
            },
        )
    )
    tpl_id = new_tpl["id"]

    # Generating with draft_pending template MUST fail with 400
    bad_gen = client.post(
        "/api/v1/studio/generate",
        json={
            "topic_id": topic_id,
            "material_ids": [material_id],
            "template_id": tpl_id,
            "personal_viewpoint": "克制的工具流比炫技更重要",
        },
    )
    assert bad_gen.status_code == 400

    # Enable the template
    _assert_ok(client.patch(f"/api/v1/templates/{tpl_id}/status", json={"status": "active"}))

    # 3. Studio Context strictly lists only active templates
    ctx = _assert_ok(client.get("/api/v1/studio/context", params={"topic_id": topic_id}))
    assert ctx["topic"]["id"] == topic_id
    assert material_id in ctx["selected_material_ids"]
    assert all(t["status"] == "active" for t in ctx["active_templates"])
    assert any(t["id"] == tpl_id for t in ctx["active_templates"])

    # 4. Studio Generate Draft
    draft = _assert_ok(
        client.post(
            "/api/v1/studio/generate",
            json={
                "topic_id": topic_id,
                "material_ids": [material_id],
                "template_id": tpl_id,
                "personal_viewpoint": "稳定周更靠结构资产与真实素材，而不是盲目换模型。",
            },
        )
    )
    article_id = draft["id"]
    assert draft["status"] == "draft"
    assert draft["generation_count"] == 1
    assert len(draft["title_options"]) == 3
    assert len(draft["outline"]) >= 3
    assert "[1]" not in draft["content_markdown"]
    assert draft["citations"][0]["material_id"] == material_id

    # Topic should be marked drafted
    topic_after = _assert_ok(client.get(f"/api/v1/topics/{topic_id}"))
    assert topic_after["status"] == "drafted"

    # 5. Studio Micro-loop Regenerate
    regen = _assert_ok(
        client.post(
            f"/api/v1/studio/articles/{article_id}/regenerate",
            json={
                "template_id": tpl_id,
                "personal_viewpoint": "把 25 分钟人工精修做成固定检查清单。",
                "instruction": "开头再精炼一些，直接给出核心判断",
                "material_ids": [material_id],
            },
        )
    )
    assert regen["generation_count"] == 2
    assert "把 25 分钟人工精修做成固定检查清单" in regen["content_markdown"]

    # 6. Studio Save Edits & Export WeChat HTML
    saved = _assert_ok(
        client.put(
            f"/api/v1/studio/articles/{article_id}",
            json={
                "title": "精修定稿：为什么 25 分钟稳定出稿靠的是骨皮分离？",
                "status": "draft",
            },
        )
    )
    assert saved["status"] == "draft"
    assert saved["title"] == "精修定稿：为什么 25 分钟稳定出稿靠的是骨皮分离？"

    wechat = _assert_ok(client.post(f"/api/v1/studio/articles/{article_id}/export-wechat"))
    assert "<section style=" in wechat["html"]
    assert wechat["plain_text"]
    assert wechat["title"] == saved["title"]

    # 7. Module 5: Articles List, Publish Backfill Validation, & Weekly Review
    articles_list = _assert_ok(client.get("/api/v1/articles"))
    assert articles_list["meta"]["total"] >= 5
    assert any(a["id"] == article_id and a["template_name"] == "E2E 闭环验证快讯模板" for a in articles_list["items"])

    # Marking published WITHOUT publish_url must return 400
    bad_publish = client.patch(
        f"/api/v1/articles/{article_id}/publish",
        json={"status": "published", "publish_url": "", "self_rating": "good"},
    )
    assert bad_publish.status_code == 400

    # Valid publish backfill
    published = _assert_ok(
        client.patch(
            f"/api/v1/articles/{article_id}/publish",
            json={
                "status": "published",
                "publish_url": "https://mp.weixin.qq.com/s/e2e-closed-loop-verified",
                "self_rating": "good",
                "review_note": "结构紧凑、溯源清晰，适合继续保留并作为标杆模板。",
            },
        )
    )
    assert published["status"] == "published"
    assert published["self_rating"] == "good"
    assert published["publish_url"] == "https://mp.weixin.qq.com/s/e2e-closed-loop-verified"

    # Single article detail
    detail = _assert_ok(client.get(f"/api/v1/articles/{article_id}"))
    assert detail["id"] == article_id
    assert detail["topic_title"]

    by_template = _assert_ok(client.get(
        "/api/v1/articles", params={"template_id": tpl_id, "status": "published"},
    ))
    item = next(a for a in by_template["items"] if a["id"] == article_id)
    assert item["template_name"] == "E2E 闭环验证快讯模板"
    assert item["self_rating"] == "good"

    # Clearing self_rating explicitly with null must persist None without losing publish_url
    cleared = _assert_ok(
        client.patch(
            f"/api/v1/articles/{article_id}/publish",
            json={"self_rating": None},
        )
    )
    assert cleared["self_rating"] is None
    assert cleared["status"] == "published"
    assert cleared["publish_url"] == "https://mp.weixin.qq.com/s/e2e-closed-loop-verified"


def test_delete_only_confirmed_article_and_its_studio_records(client: TestClient) -> None:
    payload = {"topic_id": 1, "template_id": 1, "material_ids": [1]}
    draft = _assert_ok(client.post("/api/v1/studio/generate", json=payload))
    sibling = _assert_ok(client.post("/api/v1/studio/generate", json=payload))
    article_id = draft["id"]
    path = f"/api/v1/articles/{article_id}"
    published = _assert_ok(client.patch(path + "/publish", json={
        "status": "published", "publish_url": "https://example.org/article", "review_note": "复盘",
        "use_workspace": True,
    }))
    assert client.delete(path).status_code == 422
    assert client.delete(path, params={"expected_updated_at": draft["updated_at"]}).status_code == 409
    keys = [f"studio_{kind}:{article_id}" for kind in ("annotations", "images", "variants")]
    with contextmanager(app.dependency_overrides[get_db])() as db:
        for key in keys[:2]:
            db.add(RuntimeKV(key=key, value={"items": []}))
        db.commit()
        assert db.get(DraftSnapshot, (article_id, 1)) and db.get(FinalSnapshot, article_id)
        assert db.get(RuntimeKV, keys[2])
    params = {"expected_updated_at": published["updated_at"]}
    assert _assert_ok(client.delete(path, params=params)) == {"deleted": True, "id": article_id}
    assert client.get(path).status_code == 404
    assert client.delete(path, params=params).status_code == 404
    assert _assert_ok(client.get("/api/v1/topics/1"))["status"] == "drafted"
    assert client.get(f"/api/v1/articles/{sibling['id']}").status_code == 200
    articles = _assert_ok(client.get("/api/v1/articles"))["items"]
    assert all(a["id"] != article_id for a in articles)
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.get(DraftSnapshot, (article_id, 1)) is None
        assert db.get(FinalSnapshot, article_id) is None
        assert all(db.get(RuntimeKV, key) is None for key in keys)
        assert db.get(RuntimeKV, f"studio_variants:{sibling['id']}")
