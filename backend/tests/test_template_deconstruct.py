"""Tests for WeChat/web article deconstruction, 4 genre playbooks, and presets."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.core.database import Base
from app.core.models import RuntimeKV, Template
from app.core.responses import TemplateCategory
from app.core.seed import (
    DECONSTRUCT_PRESETS_MIGRATION_KV_KEY,
    ensure_builtin_preset_templates,
)
from app.modules.templates import service as tpl_service
from app.modules.templates.deconstructor import (
    build_builtin_deconstruct_presets,
    classify_article_genre,
    fetch_article_for_deconstruct,
    parse_wechat_structure_html,
)


def _assert_ok(resp: Any) -> Any:
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["code"] == 0, body
    return body["data"]


def test_parse_wechat_structure_html_and_noise_filtering() -> None:
    html_doc = """
    <html>
      <head>
        <title>Fallback Title</title>
        <script>
          var msg_title = "为什么多数团队总在盲目追新？3个本质判断";
          var nickname = "一线观察笔记";
          var ct = "1733961600";
        </script>
      </head>
      <body>
        <div id="js_name">一线观察笔记</div>
        <div id="js_content">
          <h2>一、现象切入</h2>
          <p>第一段介绍当前行业现象与普遍误区。</p>
          <p><strong>暴论一：工具越重越慢</strong></p>
          <p>第二段展开核心机制对比与验证数据。</p>
          <pre><code>pipeline run --verify</code></pre>
          <img src="https://example.com/chart-1.png" />
          <p>点击上方蓝字关注我们</p>
          <p>阅读原文</p>
          <p>完</p>
        </div>
      </body>
    </html>
    """
    parsed = parse_wechat_structure_html(html_doc, "https://mp.weixin.qq.com/s/demo-post")
    assert parsed["success"] is True
    assert parsed["blocked"] is False
    assert parsed["title"] == "为什么多数团队总在盲目追新？3个本质判断"
    assert parsed["author"] == "一线观察笔记"
    assert parsed["publish_date"] is not None
    assert len(parsed["publish_date"]) == 10
    assert parsed["image_count"] == 1
    assert parsed["code_block_count"] == 1

    heading_texts = [h["text"] for h in parsed["headings"]]
    assert "一、现象切入" in heading_texts
    assert "暴论一：工具越重越慢" in heading_texts
    assert "点击上方蓝字关注我们" not in parsed["content_markdown"]
    assert "阅读原文" not in parsed["content_markdown"]
    assert "\n完" not in parsed["content_markdown"]


@pytest.mark.parametrize(
    "marker",
    ["wappoc_appmsgcaptcha", "环境异常，请在微信客户端打开"],
)
def test_parse_wechat_blocked_without_bypass(marker: str) -> None:
    html_doc = f"<html><body><div>{marker}</div></body></html>"
    parsed = parse_wechat_structure_html(html_doc, "https://mp.weixin.qq.com/s/blocked-post")
    assert parsed["success"] is False
    assert parsed["blocked"] is True
    assert "粘贴" in parsed["error"]


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/secret",
        "http://169.254.169.254/latest/meta-data",
    ],
)
def test_fetch_article_ssrf_guard(url: str) -> None:
    res = asyncio.run(fetch_article_for_deconstruct(url))
    assert res["success"] is False
    assert res["blocked"] is False
    assert res["error"]


def test_classify_article_genre_four_categories() -> None:
    opinion_res = classify_article_genre(
        {
            "title": "为什么大多数团队正在做无用功？关于自动化写作的3个暴论与真相",
            "headings": [
                {"level": 2, "text": "暴论一：效率不是靠堆工具，而是靠删步骤"},
                {"level": 2, "text": "暴论二：其实真正的壁垒必然在结构沉淀？"},
            ],
            "content_markdown": "暴论一：先立论。暴论二：再拆案例。暴论三：终局判断。" + ("内容推演。" * 80),
            "word_count": 1800,
            "paragraph_count": 14,
            "heading_count": 2,
            "image_count": 1,
            "code_block_count": 0,
        }
    )
    assert opinion_res["category"] == TemplateCategory.OPINION_CLASH.value
    assert len(opinion_res["reasons"]) >= 2

    quick_res = classify_article_genre(
        {
            "title": "刚刚发布轻量推理升级公告：本周最值得关注的3个迁移变化",
            "headings": [{"level": 2, "text": "核心变化要点"}],
            "content_markdown": "官方发布最新公告并明确积分与权益迁移窗口。",
            "word_count": 480,
            "paragraph_count": 5,
            "heading_count": 1,
            "image_count": 0,
            "code_block_count": 0,
        }
    )
    assert quick_res["category"] == TemplateCategory.QUICK_COMMENT.value
    assert len(quick_res["reasons"]) >= 2

    tool_res = classify_article_genre(
        {
            "title": "实测新一代工作流工具7天：从零上手到选型定价全记录",
            "headings": [
                {"level": 2, "text": "一、任务链路设置"},
                {"level": 2, "text": "二、实测对比矩阵"},
                {"level": 2, "text": "三、免费额度与替代选型"},
            ],
            "content_markdown": "跑通完整任务链路，对比工具矩阵与调度算账，给出免费额度与定价选型建议。",
            "word_count": 1900,
            "paragraph_count": 16,
            "heading_count": 3,
            "image_count": 3,
            "code_block_count": 1,
        }
    )
    assert tool_res["category"] == TemplateCategory.TOOL_REVIEW.value
    assert len(tool_res["reasons"]) >= 2

    deep_res = classify_article_genre(
        {
            "title": "深度拆解内容生产闭环的底层架构与核心机制原理图解",
            "headings": [
                {"level": 2, "text": "一、问题定义"},
                {"level": 3, "text": "1.1 表层症状与真实瓶颈"},
                {"level": 2, "text": "二、三层架构机制"},
                {"level": 2, "text": "三、边界条件拆解"},
                {"level": 2, "text": "四、落地验证流程"},
                {"level": 2, "text": "五、复盘结论"},
            ],
            "content_markdown": "长文深度原理分析与底层架构机制演进。" * 40,
            "word_count": 3200,
            "paragraph_count": 26,
            "heading_count": 6,
            "image_count": 8,
            "code_block_count": 2,
        }
    )
    assert deep_res["category"] == TemplateCategory.DEEP_DIVE.value
    assert len(deep_res["reasons"]) >= 2


def test_builtin_deconstruct_presets_zero_brand_names() -> None:
    presets = build_builtin_deconstruct_presets()
    assert len(presets) == 4
    categories = {p["category"] for p in presets}
    assert categories == {cat.value for cat in TemplateCategory}

    banned_brands = ("OpenClaw", "字节跳动", "腾讯", "OpenAI", "Claude", "Manus")
    serialized = str(presets)
    for brand in banned_brands:
        assert brand not in serialized, f"Preset leaked brand name: {brand}"


def test_ensure_builtin_preset_templates_runtime_kv_guard(tmp_path: Path) -> None:
    db_file = tmp_path / "preset_migration_test.db"
    test_engine = create_engine(
        f"sqlite:///{db_file.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(bind=test_engine)
    SessionFactory = sessionmaker(autocommit=False, autoflush=False, bind=test_engine)

    with SessionFactory() as db:
        first_inserted = ensure_builtin_preset_templates(db)
        assert first_inserted is True
        assert db.query(Template).count() == 4
        assert db.get(RuntimeKV, DECONSTRUCT_PRESETS_MIGRATION_KV_KEY) is not None

        # Second startup must be no-op
        assert ensure_builtin_preset_templates(db) is False
        assert db.query(Template).count() == 4

        # Deleting one preset must not resurrect it on next startup
        one_tpl = db.query(Template).first()
        assert one_tpl is not None
        db.delete(one_tpl)
        db.commit()

        assert ensure_builtin_preset_templates(db) is False
        assert db.query(Template).count() == 3


def test_templates_fetch_url_deconstruct_and_seed_endpoints(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def mock_fetch_ok(url: str) -> dict[str, Any]:
        return {
            "success": True,
            "blocked": False,
            "url": url,
            "title": "深度拆解轻量工作流的底层原理与结构设计",
            "author": "结构研究社",
            "publish_date": "2026-12-10",
            "word_count": 2100,
            "paragraph_count": 15,
            "heading_count": 4,
            "image_count": 3,
            "code_block_count": 0,
            "headings": [
                {"level": 2, "text": "一、问题本质校准"},
                {"level": 2, "text": "二、核心机制拆解"},
                {"level": 2, "text": "三、三类场景落地边界"},
                {"level": 2, "text": "四、行动清单"},
            ],
            "opening": "很多团队卡在半路，不是因为工具不够多，而是没有先把结构抽出来。",
            "ending": "建议本周先挑一篇文章跑通去内容化拆解，欢迎评论区聊聊你的卡点。",
            "content_markdown": "## 一、问题本质校准\n\n正文拆解。\n\n## 二、核心机制拆解\n\n深入机制。",
        }

    async def mock_fetch_blocked(url: str) -> dict[str, Any]:
        return {
            "success": False,
            "blocked": True,
            "url": url,
            "error": "触发微信验证，请复制正文后粘贴拆解。",
        }

    # 1. POST /fetch-url success & blocked
    monkeypatch.setattr(tpl_service, "fetch_article_for_deconstruct", mock_fetch_ok)
    fetch_ok_data = _assert_ok(
        client.post(
            "/api/v1/templates/fetch-url",
            json={"url": "https://mp.weixin.qq.com/s/mock-ok"},
        )
    )
    assert fetch_ok_data["success"] is True
    assert fetch_ok_data["needs_manual_paste"] is False
    assert fetch_ok_data["article_info"]["title"] == "深度拆解轻量工作流的底层原理与结构设计"
    assert fetch_ok_data["genre_guess"]["category"] == TemplateCategory.DEEP_DIVE.value

    monkeypatch.setattr(tpl_service, "fetch_article_for_deconstruct", mock_fetch_blocked)
    fetch_blocked_data = _assert_ok(
        client.post(
            "/api/v1/templates/fetch-url",
            json={"url": "https://mp.weixin.qq.com/s/mock-blocked"},
        )
    )
    assert fetch_blocked_data["success"] is False
    assert fetch_blocked_data["blocked"] is True
    assert fetch_blocked_data["needs_manual_paste"] is True

    # 2. POST /deconstruct-url (URL success)
    monkeypatch.setattr(tpl_service, "fetch_article_for_deconstruct", mock_fetch_ok)
    dec_ok = _assert_ok(
        client.post(
            "/api/v1/templates/deconstruct-url",
            json={
                "url": "https://mp.weixin.qq.com/s/mock-ok",
                "highlight_note": "保留机制递进节奏",
            },
        )
    )
    assert dec_ok["needs_manual_paste"] is False
    assert dec_ok["category"] == TemplateCategory.DEEP_DIVE.value
    assert len(dec_ok["category_reasons"]) >= 1
    assert len(dec_ok["structure_map"]) >= 3
    assert set(dec_ok["pacing_notes"].keys()) == {
        "opening_strategy",
        "paragraph_rhythm",
        "heading_style",
        "ending_strategy",
    }
    assert dec_ok["opening_hook"]["hook_type"]
    assert len(dec_ok["argument_slots"]) >= 2
    assert len(dec_ok["title_formulas"]) >= 2

    # 3. POST /deconstruct-url (URL blocked -> manual fallback signal)
    monkeypatch.setattr(tpl_service, "fetch_article_for_deconstruct", mock_fetch_blocked)
    dec_blocked = _assert_ok(
        client.post(
            "/api/v1/templates/deconstruct-url",
            json={"url": "https://mp.weixin.qq.com/s/mock-blocked"},
        )
    )
    assert dec_blocked["needs_manual_paste"] is True
    assert dec_blocked["blocked"] is True
    assert dec_blocked["fetch_error"]

    # 4. POST /deconstruct-url (manual fallback with & without category_override)
    dec_manual_override = _assert_ok(
        client.post(
            "/api/v1/templates/deconstruct-url",
            json={
                "manual_title": "实测工作流：如何把日常写作耗时砍半",
                "manual_content": "## 一、现状痛点\n\n过去耗时两小时。\n\n## 二、新做法\n\n固定骨架后稳定输出。",
                "category_override": "tool_review",
            },
        )
    )
    assert dec_manual_override["needs_manual_paste"] is False
    assert dec_manual_override["source_mode"] == "manual_paste"
    assert dec_manual_override["category"] == "tool_review"
    assert len(dec_manual_override["structure_map"]) >= 2

    dec_manual_auto = _assert_ok(
        client.post(
            "/api/v1/templates/deconstruct-url",
            json={
                "manual_title": "为什么大多数团队会走弯路？3个反共识暴论",
                "manual_content": "## 暴论一：别堆工具\n\n不是越多越好。\n\n## 暴论二：机制优先\n\n结构决定下限。",
            },
        )
    )
    assert dec_manual_auto["category"] == "opinion_clash"

    # 5. POST /seed-presets idempotency & partial re-seed after manual deletion
    seed_first = _assert_ok(client.post("/api/v1/templates/seed-presets"))
    assert seed_first["inserted_count"] == 4
    assert seed_first["skipped_count"] == 0
    assert len(seed_first["inserted"]) == 4

    seed_second = _assert_ok(client.post("/api/v1/templates/seed-presets"))
    assert seed_second["inserted_count"] == 0
    assert seed_second["skipped_count"] == 4

    deleted_id = seed_first["inserted"][0]["id"]
    _assert_ok(client.delete(f"/api/v1/templates/{deleted_id}"))

    seed_third = _assert_ok(client.post("/api/v1/templates/seed-presets"))
    assert seed_third["inserted_count"] == 1
    assert seed_third["skipped_count"] == 3
