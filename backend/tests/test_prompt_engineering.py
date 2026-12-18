"""Prompt compilation, draft quality, model integration, and Studio API contracts."""

from __future__ import annotations

import asyncio
import json
from contextlib import closing
from typing import Any

import httpx
import pytest
from fake_llm import MockLLMClient
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.core import llm, prompts
from app.core.database import get_db
from app.core.draft_quality import (
    count_forbidden_hits,
    evaluate_draft_quality,
    strip_invalid_citations,
)
from app.core.models import RuntimeKV
from app.modules.studio import service

STUDIO = "/api/v1/studio"
TOPIC = {"title": "编辑工作流复盘", "one_line_summary": "团队对照两套发布流程。"}
MATERIALS = [
    {"id": 27, "title": "颠覆旧流程", "summary": "五位编辑记录了耗时。", "source_name": "实测"},
    {
        "id": 38,
        "title": "发布回顾",
        "content": "耗时从三十分钟降到二十分钟。",
        "source_name": "回顾",
    },
]
TEMPLATE = {
    "name": "实测模板",
    "category": "tool_review",
    "opening_hook": {
        "hook_type": "先亮结论",
        "writing_instruction": "对比两组耗时",
        "suggested_words": 110,
    },
    "argument_slots": [
        {
            "slot_name": "事实核对",
            "progression_logic": "建立基线",
            "writing_guidance": "引用原始计时",
        },
    ],
    "tone_style": "冷静平实",
    "forbidden_words": ["颠覆", "震撼"],
}
CONTROLS = {"length_preset": "deep", "style_preset": "sharp"}


def test_wechat_drafts_use_facts_without_feed_byline_or_duplicated_summary():
    fact = "单次处理从三十分钟缩短到二十分钟。"
    materials = [
        {
            "id": 41,
            "title": "处理流程更新",
            "tags": ["AIHOT 报道", "媒体报道"],
            "source_name": "示例周刊",
            "url": "https://weekly.example/news",
            "summary": fact,
            "content": f"12-17 06:01（北京时间） · 示例周刊 · 媒体报道。AIHOT 报道摘要：{fact}",
        },
        {
            "id": 42,
            "title": "新版说明",
            "tags": ["AIHOT 报道", "一手发布"],
            "summary": "五位编辑参加测试。",
            "content": "测试不含人工终审时间。",
        },
    ]
    before = llm._draft_citations(materials)
    bundles = [prompts.build_draft_prompt(TOPIC, materials, TEMPLATE)]
    bundles.extend(
        prompts.build_variant_prompt(i, TOPIC, materials, TEMPLATE, instruction="写给一线编辑")
        for i in range(prompts.MAX_DRAFT_VARIANTS)
    )
    for bundle in bundles:
        assert "围绕一个读者问题" in bundle.system_prompt
        assert "禁止逐家复述报道" in bundle.system_prompt
        assert "分别注明出处" not in bundle.system_prompt
        assert "交代不同信源的共识与分歧" not in bundle.user_prompt
        assert bundle.user_prompt.count(fact) == 1
        assert "测试不含人工终审时间。" in bundle.user_prompt
        assert "一手发布" in bundle.user_prompt
        for metadata in ("示例周刊", "weekly.example", "06:01", "AIHOT 报道摘要"):
            assert metadata not in bundle.user_prompt
    for bundle in bundles[1:]:
        payload = json.loads(bundle.user_prompt)
        assert payload["instruction"] == "写给一线编辑"
        assert [item["ref_index"] for item in payload["materials"]] == [1, 2]
    assert llm._draft_citations(materials) == before
    assert before[0]["source_name"] == "示例周刊" and before[0]["material_id"] == 41


def test_draft_input_preserves_sparse_references_and_full_text_without_summary():
    materials = [
        {**MATERIALS[0], "ref_index": 3},
        {
            "tags": ["AIHOT 报道", "一手发布"],
            "ref_index": 8,
            "content": "12-16 09:20（北京时间） · 发布方 · 一手发布。AIHOT 报道摘要：明年才开放。",
        },
    ]
    payload = json.loads(prompts.build_variant_prompt(0, TOPIC, materials, TEMPLATE).user_prompt)
    regular, report = payload["materials"]
    assert regular == prompts.index_materials_for_prompt(materials)[0]
    assert report["ref_index"] == 8 and report["content"] == "明年才开放。"


def test_default_wechat_length_for_every_generation_path() -> None:
    standard = prompts.LENGTH_PRESETS["standard"]
    assert standard["word_range"] == (3800, 4200)
    single = prompts.build_draft_prompt(TOPIC, MATERIALS, TEMPLATE)
    assert "4000 字" in single.user_prompt and single.max_tokens >= 10000
    for index in range(prompts.MAX_DRAFT_VARIANTS):
        variant = prompts.build_variant_prompt(index, TOPIC, MATERIALS, TEMPLATE)
        payload = json.loads(variant.user_prompt)
        assert payload["writing_controls"]["length_preset"] == "standard"
        assert "4000 字" in payload["editorial_brief"]
        assert variant.max_tokens == single.max_tokens
    for preset in ("concise", "deep"):
        other = prompts.build_draft_prompt(TOPIC, MATERIALS, TEMPLATE, length_preset=preset)
        assert other.max_tokens == 6000
        assert "4000 字" not in other.user_prompt


def test_draft_angles_keep_author_voice_without_fixed_paragraph_quotas() -> None:
    viewpoint = "我更关心这次计时算没算上终审？"
    kwargs = {"personal_viewpoint": viewpoint, "style_preset": "conversational"}
    single = prompts.build_draft_prompt(TOPIC, MATERIALS, {}, **kwargs)
    variants = [prompts.build_variant_prompt(i, TOPIC, MATERIALS, {}, **kwargs) for i in (0, 1)]
    facts, opinion = [json.loads(v.user_prompt)["editorial_brief"] for v in variants]
    assert "先写素材里一处具体变化" in facts and "开篇直接回答" not in facts
    assert "开篇直接回答" in opinion and "先写素材里一处具体变化" not in opinion
    for bundle in (single, *variants):
        assert viewpoint in bundle.user_prompt
        assert "不要把疑问写成定论" in bundle.system_prompt
        assert "不替作者编造亲测经历" in bundle.system_prompt
        assert "素材不足时允许写短" in bundle.user_prompt
        assert "36–42" not in bundle.user_prompt
        assert "低门槛互动问题" not in bundle.user_prompt
        assert "说白了" not in bundle.user_prompt


def test_draft_ending_overrides_legacy_engagement_prompts_without_editing_the_template() -> None:
    poll = "用 1 句判断收束，并抛一个低门槛二选一问题引导评论区讨论。"
    rationale = "用互动问题引导读者站队"
    template = {
        **TEMPLATE, "category": "quick_comment", "name": "热点快讯三段速评",
        "ending_action": poll, "extraction_rationale": rationale,
    }
    viewpoint = "我在意的是猜想最后经过了怎样的验证。"
    bundles = [prompts.build_draft_prompt(TOPIC, MATERIALS, template, personal_viewpoint=viewpoint)]
    bundles.extend(
        prompts.build_variant_prompt(i, TOPIC, MATERIALS, template, personal_viewpoint=viewpoint)
        for i in range(prompts.MAX_DRAFT_VARIANTS)
    )
    for bundle in bundles:
        assert "一个自然段写出作者感想" in bundle.user_prompt
        assert "不向读者提问" in bundle.system_prompt and "陈述句" in bundle.system_prompt
        assert "模板要求互动时" not in bundle.system_prompt
        assert poll not in bundle.user_prompt and rationale not in bundle.user_prompt
        assert viewpoint in bundle.user_prompt and "对比两组耗时" in bundle.user_prompt
    assert template["ending_action"] == poll and template["extraction_rationale"] == rationale
    assert poll in prompts.build_trial_preview_prompt(template, TOPIC, MATERIALS).user_prompt


@pytest.mark.parametrize(
    ("count", "budget"), [(0, 3200), (2, 3200), (3, 2200), (4, 2200), (5, 1500)]
)
def test_material_char_budget(count: int, budget: int) -> None:
    assert prompts.select_material_char_budget(count) == budget


def test_material_indexing_preserves_explicit_refs_and_truncates_at_sentence_boundary() -> None:
    sentence = "甲" * 30 + "。"
    materials = [
        {"id": 2, "material_id": 5, "ref_index": 9, "content": f"  {sentence}{'乙' * 75}  "},
        {"id": 7, "content": "丙" * 75, "summary": "摘要"},
        {"id": 8, "content": None, "url": None},
    ]
    indexed = prompts.index_materials_for_prompt(materials, max_content_chars=40)
    assert [item["ref_index"] for item in indexed] == [9, 2, 3]
    assert [item["material_id"] for item in indexed] == [5, 7, 8]
    assert [item["content"] for item in indexed] == [sentence, "丙" * 39 + "…", ""]
    assert indexed[1]["summary"] == "摘要"
    assert indexed[2]["url"] == ""
    assert materials[0]["content"].startswith("  ")


def test_editorial_brief_unpacks_the_template_and_author_controls() -> None:
    brief = prompts.compile_editorial_brief(
        TOPIC,
        MATERIALS,
        TEMPLATE,
        personal_viewpoint="先比对照组",
        instruction="交代人工验收",
        **CONTROLS,
    )
    assert brief.index("先比对照组") < brief.index("选题简报")
    for text in (
        "先亮结论",
        "对比两组耗时",
        "约 110 字",
        "事实核对",
        "建立基线",
        "引用原始计时",
        "禁用词",
        "颠覆、震撼",
        "交代人工验收",
        "长文深拆",
        "犀利克制",
        "工具实测",
        "[1] 颠覆旧流程",
        "[2] 发布回顾",
        "耗时从三十分钟降到二十分钟。",
    ):
        assert text in brief


def test_variant_prompt_preserves_json_contract_and_uses_the_requested_angle() -> None:
    bundle = prompts.build_variant_prompt(
        1,
        TOPIC,
        MATERIALS,
        TEMPLATE,
        personal_viewpoint="核对人工验收",
        instruction="压短开头",
        **CONTROLS,
    )
    payload = json.loads(bundle.user_prompt)
    assert "禁用词" in bundle.system_prompt
    assert '"editorial_plan"' in bundle.system_prompt
    assert payload["template"] == TEMPLATE
    assert payload["topic"] == TOPIC
    assert payload["personal_viewpoint"] == "核对人工验收"
    assert payload["instruction"] == "压短开头"
    assert payload["writing_controls"] == CONTROLS
    assert payload["variant_id"] == "var_2"
    assert payload["angle_summary"] == prompts.VARIANT_BLUEPRINTS[1]["angle_summary"]
    assert payload["angle_summary"] in payload["editorial_brief"]
    assert "不要为制造冲突虚构流行观点" in payload["editorial_brief"]
    assert [item["ref_index"] for item in payload["materials"]] == [1, 2]
    assert payload["materials"][1]["content"] == MATERIALS[1]["content"]
    assert MATERIALS[1]["content"] not in payload["editorial_brief"]
    with pytest.raises(ValueError, match="Unsupported variant index"):
        prompts.build_variant_prompt(2, TOPIC, MATERIALS, TEMPLATE)


def test_selection_prompt_keeps_legacy_json_keys_and_sparse_refs() -> None:
    selection = {
        "selected_text": " 原文 [7] ",
        "comment": "精简",
        "context_before": "上文",
        "context_after": "下文",
        "article_title": "复盘",
    }
    bundle = prompts.build_revise_selection_prompt(
        **selection,
        template=TEMPLATE,
        materials=[{**MATERIALS[0], "ref_index": 7}],
    )
    assert "只改写 selected_text" in bundle.system_prompt
    payload = json.loads(bundle.user_prompt)
    assert {key: payload[key] for key in selection} == selection
    assert payload["tone_style"] == TEMPLATE["tone_style"]
    assert payload["forbidden_words"] == TEMPLATE["forbidden_words"]
    assert payload["materials"][0]["ref_index"] == 7


def test_extract_and_trial_preview_prompts_use_bounded_source_material() -> None:
    extraction = prompts.build_extract_template_prompt(
        "tool_review",
        ["实测步骤", "样本二" * 2000, "样本三", "第四篇样本"],
        "请关注上手门槛",
    )
    assert "工具实测（tool_review）" in extraction.user_prompt
    assert "请关注上手门槛" in extraction.user_prompt
    assert "标杆样文 3" in extraction.user_prompt
    assert "第四篇样本" not in extraction.user_prompt
    assert "样本二" * 2000 not in extraction.user_prompt
    for field in ("title_formulas", "argument_slots", "extraction_rationale", "forbidden_words"):
        assert field in extraction.system_prompt

    materials = [{"id": i, "title": f"素材 {i}"} for i in range(1, 6)]
    preview = prompts.build_trial_preview_prompt(TEMPLATE, TOPIC, materials)
    assert "120–220 字" in preview.system_prompt
    for field in ("preview_title", "preview_outline", "preview_opening", "alignment_note"):
        assert field in preview.system_prompt
    assert "事实核对" in preview.user_prompt
    assert "[4] 素材 4" in preview.user_prompt
    assert "[5] 素材 5" not in preview.user_prompt


def _score(report: dict[str, Any], dimension: str) -> int:
    return next(item["score"] for item in report["dimensions"] if item["key"] == dimension)


def test_quality_report_scores_all_dimensions_and_flags_editable_issues() -> None:
    paragraph = "编辑查对原始记录之后，再逐条比较两种写法在不同场景中的耗时。" * 3
    base = {
        "title": "验证编辑流程的三项实测记录",
        "title_options": ["两组发布流程的耗时", "编辑记录的差异", "发布前怎么检查"],
        "outline": ["观察", "核对", "结论"],
        "citations": [{"ref_index": 1}, {"ref_index": 2}],
        "template": TEMPLATE,
        "personal_viewpoint": "逐条比较两种写法",
    }
    clean = evaluate_draft_quality(
        **base,
        content_markdown=f"{paragraph}[1]\n\n## 计时口径\n\n{paragraph}[2]\n\n## 记录差异\n\n{paragraph}",
    )
    flawed = evaluate_draft_quality(
        **{**base, "title": "【热点】震撼！！", "title_options": ["【动作】"]},
        content_markdown=f"> 模板骨架: 样板\n\n## Slot 1\n\n值得注意的是，颠覆！{paragraph * 3} [9]",
        forbidden_hits_scrubbed=1,
    )
    dimensions = {
        "anti_ai_cliche",
        "citation_grounding",
        "structure_fit",
        "mobile_readability",
        "voice_compliance",
        "headline_craft",
    }
    assert {item["key"] for item in flawed["dimensions"]} == dimensions
    assert all(_score(flawed, dim) < _score(clean, dim) for dim in dimensions)
    assert flawed["overall_score"] < clean["overall_score"]
    assert flawed["max_paragraph_chars"] > 220
    assert flawed["citation_coverage"] == 0.0
    assert flawed["invalid_refs"] == [9]
    assert flawed["cliche_hits"] == ["值得注意的是"]
    assert flawed["forbidden_hits_scrubbed"] == 1
    assert all(
        word not in json.dumps(flawed, ensure_ascii=False) for word in TEMPLATE["forbidden_words"]
    )


def test_quality_distinguishes_concrete_contrasts_from_generic_cliches() -> None:
    draft = {"title": "两组耗时对照", "title_options": [], "outline": [], "citations": []}
    concrete = evaluate_draft_quality(
        **draft,
        content_markdown="这不仅是耗时降低了十分钟，更是人工复核少了两轮。"
        "在编辑团队推动下完成了测试。一方面记录耗时，另一方面标出修改轮次。",
    )
    inflated = evaluate_draft_quality(
        **draft,
        content_markdown="这不仅是一次更新，更是一座里程碑。显而易见的事实是这一点。",
    )
    assert concrete["cliche_hits"] == []
    assert inflated["cliche_hits"] == ["不仅是……更是……", "显而易见的事实是"]
    assert _score(inflated, "anti_ai_cliche") == 80


def test_quality_flags_repeated_prose_frames_without_counting_examples() -> None:
    draft = {"title": "这意味着什么", "title_options": [], "outline": [], "citations": [{"ref_index": 1}]}
    first = "这意味着，省下的不是终审时间，而是排版时间。"
    second = "**这意味着**编辑核对的不是初稿，而是校样。[1]"
    third = "这意味着，影响交付的不是排版，而是终审。"
    examples = f"## {third}\n\n> {third}\n\n- {third}\n\n```text\n{third}\n```"
    normal = evaluate_draft_quality(**draft, content_markdown=f"{first}\n\n{second}\n\n{examples}")
    assert normal["cliche_hits"] == []
    repeated = evaluate_draft_quality(**draft, content_markdown=f"{first}\n\n{second}\n\n{third}")
    assert repeated["cliche_hits"] == ["多段以“这意味着”开头", "反复用“不是……而是……”"]
    assert _score(repeated, "anti_ai_cliche") < _score(normal, "anti_ai_cliche")
    assert repeated["cited_refs"] == normal["cited_refs"] == [1]


def test_quality_does_not_count_a_list_as_a_single_wall_of_text() -> None:
    body = "\n".join(f"{idx}. " + "核对实际发布记录。" * 8 for idx in range(1, 6))
    report = evaluate_draft_quality(
        title="核对发布记录", title_options=[], outline=[], content_markdown=body, citations=[]
    )
    assert report["paragraph_count"] == 5
    assert report["max_paragraph_chars"] < 100


def test_citation_cleanup_preserves_valid_pairs_and_non_citation_markdown() -> None:
    valid = (
        "# 标题\n\n原文 [1][2]，另见 [20](https://example.test) 和 `[30]`。\n\n"
        "\\[40]\n[50]: /link\n\n```json\n[60]\n```\n"
    )
    assert strip_invalid_citations(valid, 2) == (valid, [])
    mixed = valid.replace("原文 [1][2]，", "原文 [1][2] [9][10]，") + "正文 [0]"
    assert strip_invalid_citations(mixed, 2) == (valid + "正文", [0, 9, 10])


def test_variant_scrubs_all_display_fields_and_sanitizes_the_editorial_plan() -> None:
    draft = {
        "title": "震撼复盘",
        "title_options": ["震撼复盘", "核对"],
        "outline": ["颠覆流程"],
        "content_markdown": "\n正文震撼 [1][2][9]。\n",
        "editorial_plan": {
            "core_thesis": "保留颠覆证据",
            "reader_takeaway": "震撼检查",
            "evidence_allocation": [
                {"section": "颠覆检查", "refs": [1, 2, 9, 2, True], "key_fact": "震撼记录"},
                {"section": "", "refs": [1], "key_fact": "缺少小节"},
                "错误类型",
            ],
        },
    }
    materials = [
        {
            **MATERIALS[0],
            "url": "https://example.test/震撼",
            "source_name": "震撼现场",
            "summary": "颠覆计时",
        },
        MATERIALS[1],
    ]
    result = llm._draft_variant(
        1, draft, llm._draft_citations(materials), TEMPLATE["forbidden_words"]
    )
    assert result["title"] == "复盘"
    assert result["outline"] == ["流程"]
    assert result["content_markdown"] == "\n正文 [1][2]。\n"
    assert result["citations"][0] == {
        "ref_index": 1,
        "material_id": 27,
        "title": "旧流程",
        "url": "",
        "source_name": "现场",
        "snippet": "计时",
    }
    assert result["editorial_plan"] == {
        "core_thesis": "保留证据",
        "reader_takeaway": "检查",
        "evidence_allocation": [{"section": "检查", "refs": [1, 2], "key_fact": "记录"}],
    }
    assert result["quality_report"]["forbidden_hits_scrubbed"] == 8
    assert result["quality_report"]["cited_refs"] == [1, 2]
    assert all(
        word not in json.dumps(result, ensure_ascii=False) for word in TEMPLATE["forbidden_words"]
    )
    assert count_forbidden_hits([" bAn 禁用", "BAN"], ["禁用", "Ban"]) == 3

    draft["editorial_plan"] = {"core_thesis": 42}
    assert llm._draft_variant(0, draft, [], [])["editorial_plan"] is None


def test_mock_single_draft_retains_author_inputs_and_audits_cleaned_text() -> None:
    draft = asyncio.run(
        MockLLMClient().generate_draft(
            TOPIC, MATERIALS, TEMPLATE, "颠覆对照计时", "缩短背景", **CONTROLS
        )
    )
    assert "先下判断：**对照计时**" in draft["content_markdown"]
    assert "缩短背景" in draft["content_markdown"]
    assert draft["editorial_plan"]["core_thesis"] == "对照计时"
    assert draft["quality_report"]["forbidden_hits_scrubbed"] > 0
    assert "颠覆" not in json.dumps(draft, ensure_ascii=False)


def _adapter(model: str = "deepseek-chat") -> llm.OpenAICompatibleLLMClient:
    return llm.OpenAICompatibleLLMClient("test-key", "https://example.test/v1", model)


def _mock_transport(monkeypatch: pytest.MonkeyPatch, handler: Any) -> None:
    async_client = httpx.AsyncClient
    transport = httpx.MockTransport(handler)
    monkeypatch.setattr(
        llm.httpx, "AsyncClient", lambda **kwargs: async_client(transport=transport, **kwargs)
    )


def _model_draft(slot: str) -> dict[str, Any]:
    return {
        "title": f"{slot} 发布流程实测",
        "title_options": [f"{slot} 发布流程实测"],
        "outline": ["比较耗时"],
        "content_markdown": f"{slot} compare publishing times [1][2]",
        "editorial_plan": {"core_thesis": "实测复盘", "reader_takeaway": "人工比较耗时"},
    }


def test_deepseek_chat_payload_temperatures_are_isolated_across_concurrent_slots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def run() -> dict[str, tuple[float, float]]:
        started: dict[str, tuple[float, float]] = {}
        all_started = asyncio.Event()

        async def handler(request: httpx.Request) -> httpx.Response:
            data = json.loads(request.content)
            user = json.loads(data["messages"][1]["content"])
            slot = user.get("variant_id", "cluster")
            assert data["response_format"] == {"type": "json_object"}
            temperature = llm._REQUEST_TEMPERATURE.get()
            started[slot] = (data["temperature"], temperature)
            if len(started) == 3:
                all_started.set()
            await all_started.wait()
            assert llm._REQUEST_TEMPERATURE.get() == temperature
            content = (
                {"clusters": [{"title": "选题", "material_ids": [27, 38]}]}
                if slot == "cluster"
                else _model_draft(slot)
            )
            return httpx.Response(
                200, json={"choices": [{"message": {"content": json.dumps(content)}}]}
            )

        _mock_transport(monkeypatch, handler)
        adapter = _adapter()
        drafts, clusters = await asyncio.wait_for(
            asyncio.gather(
                adapter.generate_draft_variants(TOPIC, MATERIALS, TEMPLATE, **CONTROLS),
                adapter.cluster_materials(MATERIALS, ["编辑"]),
            ),
            timeout=3,
        )
        assert [draft["id"] for draft in drafts] == ["var_1", "var_2"]
        assert clusters[0]["title"] == "选题"
        assert llm._REQUEST_TEMPERATURE.get() == 0.4
        return started

    assert asyncio.run(run()) == {
        "var_1": (0.65, 0.65),
        "var_2": (0.80, 0.80),
        "cluster": (0.4, 0.4),
    }


def test_temperature_context_restores_its_previous_value_after_failure() -> None:
    with llm._with_temperature(0.6):
        with pytest.raises(RuntimeError), llm._with_temperature(0.8):
            assert llm._REQUEST_TEMPERATURE.get() == 0.8
            raise RuntimeError("model unavailable")
        assert llm._REQUEST_TEMPERATURE.get() == 0.6
    assert llm._REQUEST_TEMPERATURE.get() == 0.4


def test_deepseek_reasoner_omits_optional_chat_parameters_and_uses_final_content(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        payload = json.loads(request.content)
        assert "temperature" not in payload
        assert "response_format" not in payload
        assert "JSON 对象" in payload["messages"][0]["content"]
        assert "长文深拆" in payload["messages"][1]["content"]
        answer = {**_model_draft("reasoner"), "content_markdown": "颠覆实测 [1][2][8]。"}
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "message": {
                            "reasoning_content": '{"title": "private reasoning"}',
                            "content": f"<think>plan</think>\n```json\n{json.dumps(answer)}\n```",
                        }
                    }
                ]
            },
        )

    _mock_transport(monkeypatch, handler)
    result = asyncio.run(
        _adapter("deepseek-reasoner").generate_draft(
            TOPIC,
            MATERIALS,
            TEMPLATE,
            "核对",
            "直接给结果",
            **CONTROLS,
        )
    )
    assert result["content_markdown"] == "实测 [1][2]。"
    assert result["quality_report"]["forbidden_hits_scrubbed"] == 1
    assert result["editorial_plan"]["core_thesis"] == "实测复盘"
    assert [item["material_id"] for item in result["citations"]] == [27, 38]
    assert llm._REQUEST_TEMPERATURE.get() == 0.4


def test_adapter_rejects_a_truncated_completion_even_when_it_contains_nested_json(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def handler(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "length",
                        "message": {"content": '{"editorial_plan": {"core_thesis": "sample"}'},
                    }
                ]
            },
        )

    _mock_transport(monkeypatch, handler)
    with pytest.raises(HTTPException, match="长度上限") as failure:
        asyncio.run(_adapter("deepseek-reasoner").generate_draft(TOPIC, MATERIALS, TEMPLATE))
    assert failure.value.status_code == 502


def test_specialized_adapter_calls_use_each_bundle_temperature_and_contract(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = _adapter()
    expected = [
        (
            prompts.build_extract_template_prompt("tool_review", ["原始写作样本"], "看下开头"),
            {
                "suggested_name": "实测模板",
                "title_formulas": ["标题"],
                "opening_hook": {},
                "argument_slots": [],
            },
        ),
        (
            prompts.build_trial_preview_prompt(TEMPLATE, TOPIC, MATERIALS),
            {
                "preview_title": "实测预览",
                "preview_outline": [],
                "preview_opening": "开始 [1]",
                "alignment_note": "结果",
            },
        ),
        (
            prompts.build_revise_selection_prompt(
                selected_text="前文 [1]", comment="重写", template=TEMPLATE
            ),
            {
                "revised_text": "颠覆复核 [9]",
                "reason": "震撼更具体",
                "extra": "ignored",
            },
        ),
    ]

    async def fake(system: str, user: str, *, max_tokens: int) -> dict[str, Any]:
        bundle, response = expected.pop(0)
        assert (system, user, max_tokens) == (
            bundle.system_prompt,
            bundle.user_prompt,
            bundle.max_tokens,
        )
        assert llm._REQUEST_TEMPERATURE.get() == bundle.temperature
        return response

    monkeypatch.setattr(adapter, "_call_json", fake)

    async def run() -> None:
        extracted = await adapter.extract_template("tool_review", ["原始写作样本"], "看下开头")
        assert extracted["suggested_name"] == "实测模板"
        assert (await adapter.trial_preview(TEMPLATE, TOPIC, MATERIALS))[
            "preview_title"
        ] == "实测预览"
        revised = await adapter.revise_selection(
            selected_text="前文 [1]", comment="重写", template=TEMPLATE
        )
        assert revised == {"revised_text": "复核 [1]", "reason": "更具体"}
        assert llm._REQUEST_TEMPERATURE.get() == 0.4

    asyncio.run(run())
    assert expected == []


def _ok(response: httpx.Response) -> Any:
    assert response.status_code == 200, response.text
    assert response.json()["code"] == 0
    return response.json()["data"]


def _generation_input(client: TestClient) -> dict[str, Any]:
    context = _ok(client.get(f"{STUDIO}/context"))
    return {
        "topic_id": context["topic"]["id"],
        "template_id": context["recommended_template_id"],
        "material_ids": [item["id"] for item in context["available_materials"][:2]],
    }


def _variant_state(client: TestClient, article_id: int) -> dict[str, Any]:
    with closing(client.app.dependency_overrides[get_db]()) as sessions:
        record = next(sessions).get(RuntimeKV, f"studio_variants:{article_id}")
        assert record is not None
        return record.value


def test_studio_exposes_the_prompt_preset_metadata(client: TestClient) -> None:
    presets = _ok(client.get(f"{STUDIO}/prompt-presets"))
    assert presets == prompts.PROMPT_PRESETS_META
    assert [item["id"] for item in presets["length_presets"]] == ["concise", "standard", "deep"]
    assert [item["id"] for item in presets["style_presets"]] == [
        "balanced",
        "conversational",
        "sharp",
        "pragmatic",
    ]


def test_studio_persists_controls_and_refreshes_quality_on_edit_annotation_and_switch(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    received: list[tuple[str, str]] = []

    class TrackingMock(MockLLMClient):
        async def generate_draft_variants(
            self, *, length_preset: str, style_preset: str, **kwargs: Any
        ) -> list[dict[str, Any]]:
            received.append((length_preset, style_preset))
            return await super().generate_draft_variants(
                **kwargs,
                length_preset=length_preset,
                style_preset=style_preset,
            )

    monkeypatch.setattr(service, "get_llm_client", TrackingMock)
    params = _generation_input(client)
    context = _ok(client.get(f"{STUDIO}/context"))
    template = next(
        item for item in context["active_templates"] if item["id"] == params["template_id"]
    )
    forbidden = template["forbidden_words"][0]
    assert (
        client.post(f"{STUDIO}/generate", json={**params, "length_preset": "long"}).status_code
        == 422
    )
    assert client.post(f"{STUDIO}/generate", json={**params, "variant_count": 3}).status_code == 422
    generated = _ok(
        client.post(
            f"{STUDIO}/generate",
            json={**params, **CONTROLS, "personal_viewpoint": f"{forbidden}核对耗时"},
        )
    )
    article_id = generated["id"]
    path = f"{STUDIO}/articles/{article_id}"
    assert _variant_state(client, article_id)["writing_controls"] == CONTROLS
    initial = generated["draft_variants"][0]
    assert generated["quality_report"] == initial["quality_report"]
    assert generated["editorial_plan"] == initial["editorial_plan"]
    assert generated["editorial_plan"]["evidence_allocation"][0]["refs"] == [1]
    assert client.post(f"{path}/regenerate", json={"style_preset": "formal"}).status_code == 422

    regenerated = _ok(
        client.post(f"{path}/regenerate", json={**CONTROLS, "instruction": "把检查流程写出来"})
    )
    assert regenerated["generation_count"] == 2
    assert "把检查流程写出来" in regenerated["content_markdown"]
    assert received == [("deep", "sharp"), ("deep", "sharp")]
    scrubbed_count = regenerated["quality_report"]["forbidden_hits_scrubbed"]
    assert scrubbed_count > 0

    paragraph = "编辑先核对时间和原始记录，再比较各组的结果。" * 4
    opening = "值得注意的是，" + paragraph + "[1]"
    edited_body = "\n\n".join([opening, *([paragraph + "[2]"] * 7)])
    saved = _ok(client.put(path, json={"content_markdown": edited_body}))
    report = saved["quality_report"]
    assert report != regenerated["quality_report"]
    assert report["cliche_hits"] == ["值得注意的是"]
    assert report["forbidden_hits_scrubbed"] == scrubbed_count
    assert saved["draft_variants"][0]["quality_report"] == report
    assert saved["editorial_plan"] == regenerated["editorial_plan"]
    fields = {
        key: saved[key]
        for key in ("title", "title_options", "outline", "content_markdown", "citations")
    }
    deep = evaluate_draft_quality(**fields, length_preset="deep")
    standard = evaluate_draft_quality(**fields, length_preset="standard")
    assert _score(report, "mobile_readability") == _score(deep, "mobile_readability")
    assert _score(report, "mobile_readability") > _score(standard, "mobile_readability")

    annotation = _ok(
        client.post(
            f"{path}/annotations",
            json={
                "selected_text": opening,
                "start_offset": 0,
                "end_offset": len(opening),
                "comment": "删掉套话",
            },
        )
    )
    revised = _ok(
        client.post(f"{path}/annotations/{annotation['id']}/apply", json={"comment": "精简"})
    )["article"]
    assert revised["quality_report"]["cliche_hits"] == []
    assert revised["quality_report"] == revised["draft_variants"][0]["quality_report"]

    switched = _ok(client.post(f"{path}/select-variant", json={"variant_id": "var_2"}))
    assert switched["quality_report"] == regenerated["draft_variants"][1]["quality_report"]
    assert switched["editorial_plan"] == regenerated["draft_variants"][1]["editorial_plan"]
    restored = _ok(client.post(f"{path}/select-variant", json={"variant_id": "var_1"}))
    assert restored["quality_report"] == revised["quality_report"]
    assert restored["editorial_plan"] == revised["editorial_plan"]
    assert (
        restored
        == _ok(client.get(f"{STUDIO}/context", params={"article_id": article_id}))["article"]
    )
    state = _variant_state(client, article_id)
    assert state["writing_controls"] == CONTROLS
    assert state["items"] == restored["draft_variants"]


def test_studio_accepts_a_single_draft_override_without_new_keywords(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class LegacyMock(MockLLMClient):
        async def generate_draft(
            self, topic, materials, template, personal_viewpoint="", instruction=""
        ):
            return {"title": "既有稿件适配器", "content_markdown": "人工核对结果。[1]"}

    monkeypatch.setattr(service, "get_llm_client", LegacyMock)
    result = _ok(
        client.post(
            f"{STUDIO}/generate",
            json={
                **_generation_input(client),
                **CONTROLS,
                "variant_count": 1,
            },
        )
    )
    assert result["title"] == "既有稿件适配器"
    assert result["quality_report"]["cited_refs"] == [1]
    assert result["quality_report"]["forbidden_hits_scrubbed"] == 0
    assert result["editorial_plan"] is None
