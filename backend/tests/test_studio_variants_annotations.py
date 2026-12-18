"""Studio draft variants and selection revision API coverage."""

from __future__ import annotations

import asyncio
import json
from collections import Counter
from typing import Any

import httpx
import pytest
from fake_llm import MockLLMClient
from fastapi import HTTPException, Request
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.llm import OpenAICompatibleLLMClient
from app.core.models import DraftSnapshot, RuntimeKV
from app.main import app
from app.modules.studio import router, service
from app.modules.studio.schemas import StudioGenerateRequest

STUDIO = "/api/v1/studio"
TOPIC = {"title": "编辑工作台", "one_line_summary": "团队测试了新的编辑流程。"}
MATERIALS = [
    {"id": 21, "title": "颠覆旧流程", "summary": "5 个编辑使用了新流程。", "source_name": "实测记录"},
    {"id": 34, "title": "发布回顾", "summary": "耗时从 30 分钟降至 20 分钟。", "source_name": "团队回顾"},
]
TEMPLATE = {
    "argument_slots": [{"slot_name": "事实核对", "progression_logic": "保留一手资料"}],
    "tone_style": "克制、务实",
    "forbidden_words": ["颠覆", "震撼"],
}
VARIANT_LABELS = ["方案 A · 事实深挖版", "方案 B · 观点犀利版"]


def _ok(response: httpx.Response) -> Any:
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["code"] == 0
    return body["data"]


def _generate(client: TestClient, **overrides: Any) -> dict[str, Any]:
    context = _ok(client.get(f"{STUDIO}/context"))
    return _ok(
        client.post(
            f"{STUDIO}/generate",
            json={
                "topic_id": context["topic"]["id"],
                "template_id": context["recommended_template_id"],
                "material_ids": [material["id"] for material in context["available_materials"][:2]],
                **overrides,
            },
        )
    )


@pytest.fixture()
def article_path(client: TestClient) -> str:
    return f"{STUDIO}/articles/{_generate(client)['id']}"


def _annotate(
    client: TestClient,
    article_path: str,
    text: str,
    offset: int,
    comment: str = "精简",
    variant_id: str | None = None,
) -> dict[str, Any]:
    return _ok(
        client.post(
            f"{article_path}/annotations",
            json={
                "selected_text": text,
                "start_offset": offset,
                "end_offset": offset + len(text),
                "comment": comment,
                "variant_id": variant_id,
            },
        )
    )


def test_mock_drafts_have_distinct_angles_and_grounded_citations() -> None:
    adapter = MockLLMClient()
    drafts = asyncio.run(adapter.generate_draft_variants(TOPIC, MATERIALS, TEMPLATE, variant_count=4))
    assert [draft["id"] for draft in drafts] == ["var_1", "var_2"]
    assert [draft["label"] for draft in drafts] == VARIANT_LABELS
    assert len({draft["angle_summary"] for draft in drafts}) == 2
    assert len({draft["title"] for draft in drafts}) == 2
    assert len({draft["content_markdown"].split("\n\n")[1] for draft in drafts}) == 2
    assert len({tuple(draft["outline"]) for draft in drafts}) == 2
    for draft in drafts:
        assert len(draft["title_options"]) == 3
        assert "## 事实核对\n\n" in draft["content_markdown"]
        assert "颠覆" not in json.dumps(draft, ensure_ascii=False)
        assert all(f"[{i}]" in draft["content_markdown"] for i in (1, 2))
        assert [citation["material_id"] for citation in draft["citations"]] == [21, 34]
    assert len(asyncio.run(adapter.generate_draft_variants(TOPIC, MATERIALS, TEMPLATE, variant_count=0))) == 1


def test_openai_runs_variants_concurrently_and_retries_only_failed_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = OpenAICompatibleLLMClient("key", "https://example.test/v1", "test")
    calls: Counter[str] = Counter()

    async def run() -> list[dict[str, Any]]:
        all_started = asyncio.Event()

        async def fake_call(system: str, user: str, *, max_tokens: int) -> dict[str, Any]:
            payload = json.loads(user)
            slot = payload["variant_id"]
            calls[slot] += 1
            if len(calls) == 2:
                all_started.set()
            await all_started.wait()
            assert "禁用词" in system and max_tokens >= 4000
            assert payload["template"] == TEMPLATE
            assert [m["ref_index"] for m in payload["materials"]] == [1, 2]
            assert payload["angle_summary"]
            if slot == "var_2" and calls[slot] == 1:
                raise httpx.ReadTimeout("first attempt")
            return {
                "title": f"颠覆{slot}",
                "title_options": [f"颠覆{slot}"],
                "outline": ["颠覆开头"],
                "content_markdown": f"# 颠覆{slot}\n\n正文震撼 [1][2]",
                "citations": [{"material_id": 999}],
            }

        monkeypatch.setattr(adapter, "_call_json", fake_call)
        return await asyncio.wait_for(adapter.generate_draft_variants(TOPIC, MATERIALS, TEMPLATE), 3)

    drafts = asyncio.run(run())
    assert calls == {"var_1": 1, "var_2": 2}
    assert [draft["title"] for draft in drafts] == ["var_1", "var_2"]
    assert drafts[1]["outline"] == ["开头"]
    assert drafts[1]["content_markdown"] == "# var_2\n\n正文 [1][2]"
    assert [cite["material_id"] for cite in drafts[0]["citations"]] == [21, 34]


def test_stream_exposes_first_saved_draft_before_the_others_and_preserves_edits(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    ctx = _ok(client.get(f"{STUDIO}/context"))
    request = StudioGenerateRequest(
        topic_id=ctx["topic"]["id"], template_id=ctx["recommended_template_id"],
        material_ids=[ctx["available_materials"][0]["id"]],
    )
    adapter = OpenAICompatibleLLMClient("key", "https://example.test/v1", "test")
    monkeypatch.setattr(service, "get_llm_client", lambda: adapter)

    async def run() -> None:
        release_first_slot = asyncio.Event()
        calls = Counter()

        async def fake_call(_system, user, **_kwargs):
            slot = json.loads(user)["variant_id"]
            calls[slot] += 1
            if slot == "var_1":
                await release_first_slot.wait()
            return {"title_options": [slot], "outline": ["开头"], "content_markdown": f"正文 {slot}"}

        monkeypatch.setattr(adapter, "_call_json", fake_call)
        sessions = app.dependency_overrides[get_db]()
        db = next(sessions)
        # TestClient buffers streams. Drive the real response iterator to verify timing.
        http = Request({"type": "http", "scheme": "https", "path": "/", "headers": [(b"host", b"test")]})
        response = await router.generate_draft(request, db, http, stream=True)
        events = response.body_iterator
        try:
            assert not (await anext(events)).strip()
            first = json.loads(await asyncio.wait_for(anext(events), 3))["article"]
            assert first["selected_variant_id"] == "var_2"
            assert len(first["draft_variants"]) == 1
            path = f"{STUDIO}/articles/{first['id']}"
            saved = _ok(client.put(path, json={
                "expected_updated_at": first["updated_at"], "content_markdown": "手动编辑",
            }))
            release_first_slot.set()
            assert json.loads(await anext(events))["variant"]["id"] == "var_1"
            switched = _ok(client.post(path + "/select-variant", json={
                "expected_updated_at": saved["updated_at"], "variant_id": "var_1",
            }))
            assert json.loads(await anext(events)) == {"done": True}
            current = _ok(client.get(f"{STUDIO}/context?article_id={first['id']}"))["article"]
            assert current["updated_at"] == switched["updated_at"]
            assert current["selected_variant_id"] == "var_1"
            assert [v["id"] for v in current["draft_variants"]] == ["var_1", "var_2"]
            assert current["draft_variants"][1]["content_markdown"] == "手动编辑"
            originals = db.get(DraftSnapshot, (first["id"], 1)).originals
            assert len(originals) == 2 and originals["var_2"]["content_markdown"] == "正文 var_2"
            assert calls == {"var_1": 1, "var_2": 1}
        finally:
            await events.aclose()
            sessions.close()

    asyncio.run(run())


def test_stream_regeneration_keeps_successful_variants_on_partial_failure(
    client: TestClient, article_path: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    adapter = OpenAICompatibleLLMClient("key", "https://example.test/v1", "test")

    async def fake_call(_system, user, **_kwargs):
        slot = json.loads(user)["variant_id"]
        if slot == "var_2":
            raise httpx.ReadTimeout("timeout")
        return {"title_options": [slot], "outline": ["开头"], "content_markdown": f"新正文 {slot}"}

    monkeypatch.setattr(adapter, "_call_json", fake_call)
    monkeypatch.setattr(service, "get_llm_client", lambda: adapter)
    response = client.post(f"{article_path}/regenerate?stream=true", json={})
    assert response.headers["content-type"].startswith("application/x-ndjson")
    first, end = [json.loads(line) for line in response.iter_lines() if line]
    assert first["article"]["generation_count"] == 2
    assert end == {"done": True}
    saved = _ok(client.get(f"{STUDIO}/context?article_id={first['article']['id']}"))["article"]
    assert saved["content_markdown"] == "新正文 var_1"
    assert [v["id"] for v in saved["draft_variants"]] == ["var_1"]
    error = client.post(f"{article_path}/regenerate?stream=true", json={"template_id": 999999})
    assert "error" in error.json()


def test_openai_variant_failures_translate_or_fall_back(monkeypatch: pytest.MonkeyPatch) -> None:
    adapter = OpenAICompatibleLLMClient("key", "https://example.test/v1", "test")
    calls: Counter[str] = Counter()

    async def timeout(_system: str, user: str, **_kwargs: Any) -> dict[str, Any]:
        calls[json.loads(user)["variant_id"]] += 1
        raise httpx.ReadTimeout("upstream timeout")

    monkeypatch.setattr(adapter, "_call_json", timeout)
    with pytest.raises(HTTPException) as failure:
        asyncio.run(adapter.generate_draft_variants(TOPIC, MATERIALS, TEMPLATE, variant_count=2))
    assert failure.value.status_code == 504
    assert calls == {"var_1": 2, "var_2": 2}


def test_selection_adapters_follow_comment_and_preserve_citations(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    mock = MockLLMClient()
    excerpt = "值得注意的是，我们使用者进行了对照。[1][2]"
    concise = asyncio.run(mock.revise_selection(selected_text=excerpt, comment="精简", template=TEMPLATE))
    assert len(concise["revised_text"]) < len(excerpt)
    assert "[1][2]" in concise["revised_text"]
    grounded = asyncio.run(
        mock.revise_selection(
            selected_text="我们进行了对照。", comment="补充数据", template=TEMPLATE, materials=MATERIALS
        )
    )
    assert "5 个编辑" in grounded["revised_text"] and "[1]" in grounded["revised_text"]

    adapter = OpenAICompatibleLLMClient("key", "https://example.test/v1", "test")

    async def fake_call(system: str, user: str, *, max_tokens: int) -> dict[str, str]:
        payload = json.loads(user)
        assert "只改写 selected_text" in system and max_tokens
        assert payload["selected_text"] == f" {excerpt} "
        assert payload["comment"] == "语气克制"
        assert payload["context_before"] == "上一段"
        assert payload["context_after"] == "下一段"
        assert payload["article_title"] == TOPIC["title"]
        assert payload["tone_style"] == TEMPLATE["tone_style"]
        assert payload["forbidden_words"] == TEMPLATE["forbidden_words"]
        assert payload["materials"][1]["ref_index"] == 2
        return {"revised_text": "颠覆编辑做了对照。[2][9]", "reason": "震撼改为中性措辞"}

    monkeypatch.setattr(adapter, "_call_json", fake_call)
    revision = asyncio.run(
        adapter.revise_selection(
            selected_text=f" {excerpt} ",
            comment="语气克制",
            context_before="上一段",
            context_after="下一段",
            template=TEMPLATE,
            materials=MATERIALS,
            article_title=TOPIC["title"],
        )
    )
    assert revision == {"revised_text": " 编辑做了对照。 [1][2] ", "reason": "改为中性措辞"}


def test_switch_preserves_unsaved_edits_and_save_syncs_the_active_variant(
    client: TestClient, article_path: str,
) -> None:
    article_id = int(article_path.rsplit("/", 1)[1])
    initial = _ok(client.get(f"{STUDIO}/context", params={"article_id": article_id}))["article"]
    assert initial["selected_variant_id"] == "var_1"
    assert initial["title"] == initial["draft_variants"][0]["title"]
    assert initial["annotations"] == []
    current = {
        "title": "未保存的标题",
        "title_options": ["未保存的候选"],
        "outline": ["未保存的提纲"],
        "content_markdown": "# 未保存正文\n\n第一段。",
    }
    switched = _ok(
        client.post(
            f"{article_path}/select-variant",
            json={"variant_id": "var_2", **{f"current_{field}": value for field, value in current.items()}},
        )
    )
    assert switched["selected_variant_id"] == "var_2"
    assert switched["content_markdown"] == initial["draft_variants"][1]["content_markdown"]
    assert switched["citations"] == initial["draft_variants"][1]["citations"]
    assert all(switched["draft_variants"][0][field] == value for field, value in current.items())

    saved_fields = {"title": "定稿", "title_options": [], "outline": ["提纲"], "content_markdown": ""}
    saved = _ok(client.put(article_path, json={**saved_fields, "status": "ready"}))
    assert saved["status"] == "ready"
    assert all(saved["draft_variants"][1][field] == value for field, value in saved_fields.items())
    missing = client.post(
        f"{article_path}/select-variant", json={"variant_id": "missing", "current_title": "不可提交"}
    )
    assert missing.status_code == 404
    restored = _ok(client.post(f"{article_path}/select-variant", json={"variant_id": "var_1"}))
    assert restored["draft_variants"][1]["title"] == saved_fields["title"]
    assert all(restored[field] == value for field, value in current.items())


def test_single_variant_legacy_mock_and_regenerate_clear_annotations(
    client: TestClient, monkeypatch: pytest.MonkeyPatch,
) -> None:
    class SingleDraftOverride(MockLLMClient):
        async def generate_draft(self, **_kwargs: Any) -> dict[str, Any]:
            return {"title": "兼容标题", "title_options": ["兼容标题"], "content_markdown": "旧适配器"}

    monkeypatch.setattr(service, "get_llm_client", SingleDraftOverride)
    draft = _generate(client, variant_count=1)
    path = f"{STUDIO}/articles/{draft['id']}"
    assert draft["title"] == "兼容标题"
    assert draft["draft_variants"][0]["content_markdown"] == "旧适配器"
    _annotate(client, path, "旧适配器", 0)

    monkeypatch.setattr(service, "get_llm_client", MockLLMClient)
    regenerated = _ok(
        client.post(f"{path}/regenerate", json={"variant_count": 2, "instruction": "缩短开头"})
    )
    assert regenerated["generation_count"] == 2
    assert regenerated["selected_variant_id"] == "var_1"
    assert len(regenerated["draft_variants"]) == 2
    assert "缩短开头" in regenerated["content_markdown"]
    assert regenerated["annotations"] == _ok(client.get(f"{path}/annotations")) == []
    assert client.post(f"{path}/regenerate", json={"variant_count": 3}).status_code == 422


def test_saved_third_variant_remains_selectable_until_regeneration(client: TestClient) -> None:
    article = _generate(client)
    assert len(article["draft_variants"]) == 2
    path = f"{STUDIO}/articles/{article['id']}"
    sessions = app.dependency_overrides[get_db]()
    try:
        db = next(sessions)
        row = db.get(RuntimeKV, f"studio_variants:{article['id']}")
        legacy = {**row.value["items"][0], "id": "var_3", "label": "方案 C", "content_markdown": "旧稿"}
        row.value = {**row.value, "items": [*row.value["items"], legacy]}
        db.commit()
    finally:
        sessions.close()
    selected = _ok(client.post(f"{path}/select-variant", json={"variant_id": "var_3"}))
    assert selected["content_markdown"] == "旧稿"
    regenerated = _ok(client.post(f"{path}/regenerate", json={}))
    assert [v["id"] for v in regenerated["draft_variants"]] == ["var_1", "var_2"]


def test_annotation_create_list_validate_and_delete(client: TestClient, article_path: str) -> None:
    path = f"{article_path}/annotations"
    _ok(client.post(f"{article_path}/select-variant", json={"variant_id": "var_2"}))
    first = _annotate(client, article_path, " 原句 ", 5, " 克制 ")
    second = _annotate(client, article_path, "另一段", 15, variant_id="var_1")
    assert first["id"].startswith("ann_") and len(first["id"]) == 14
    assert first["selected_text"] == " 原句 "
    assert first["comment"] == "克制"
    assert first["status"] == "open" and first["variant_id"] == "var_2"
    assert first["created_at"] == first["updated_at"]
    assert first["revised_text"] == first["revision_reason"] == ""
    assert _ok(client.get(path)) == [first, second]
    for invalid in ({"end_offset": 5}, {"selected_text": " "}, {"comment": " "}):
        payload = {"selected_text": "原句", "start_offset": 5, "end_offset": 7, "comment": "精简"}
        assert client.post(path, json={**payload, **invalid}).status_code == 422
    deleted = _ok(client.delete(f"{path}/{first['id']}"))
    assert deleted == {"deleted": True, "id": first["id"], "annotations": [second]}
    assert _ok(client.get(path)) == [second]
    assert client.delete(f"{path}/{first['id']}").status_code == 404


def test_annotations_work_on_an_article_created_before_variants(
    client: TestClient,
) -> None:
    legacy_id = _ok(client.get("/api/v1/articles"))["items"][0]["id"]
    path = f"{STUDIO}/articles/{legacy_id}"
    original = "值得注意的是，我们记录了原始数据。[1]"
    saved = _ok(client.put(path, json={"content_markdown": original}))
    assert saved["draft_variants"] == []
    assert saved["selected_variant_id"] is None
    annotation = _annotate(client, path, original, 0)
    assert annotation["variant_id"] is None
    revised = _ok(client.post(f"{path}/annotations/apply-all", json={}))
    assert revised["applied_count"] == 1
    assert revised["article"]["content_markdown"] == "我们记录了原始数据。[1]"
    assert revised["article"]["draft_variants"] == []


def test_apply_uses_nearest_span_preserves_citations_and_shifts_offsets(
    client: TestClient, article_path: str,
) -> None:
    selected = "值得注意的是，这套流程其实节省了时间。[1][2]"
    tail = "下一个选区。"
    original = f"{selected}\n\n第二处：{selected}\n\n{tail}"
    working = original.replace("第二处：", "第二处（已调整）：")
    _ok(client.put(article_path, json={"content_markdown": original}))
    annotation = _annotate(client, article_path, selected, original.rindex(selected), "案例")
    next_annotation = _annotate(client, article_path, tail, working.index(tail))
    foreign = _annotate(client, article_path, tail, working.index(tail), variant_id="var_2")

    url = f"{article_path}/annotations/{annotation['id']}/apply"
    applied = _ok(client.post(url, json={"content_markdown": working, "comment": "精简"}))
    revised = applied["annotation"]["revised_text"]
    assert revised == "这套流程节省了时间。[1][2]"
    start = working.rindex(selected)
    assert applied["annotation"]["start_offset"] == start
    assert applied["annotation"]["end_offset"] == start + len(revised)
    assert applied["annotation"]["status"] == "applied"
    assert applied["annotation"]["revision_reason"]
    assert applied["article"]["content_markdown"] == working[:start] + revised + working[start + len(selected):]
    assert applied["article"]["draft_variants"][0]["content_markdown"] == applied["article"]["content_markdown"]
    _, shifted, unchanged = applied["annotations"]
    assert shifted["start_offset"] == next_annotation["start_offset"] + len(revised) - len(selected)
    assert shifted["end_offset"] == shifted["start_offset"] + len(tail)
    assert unchanged == foreign
    assert _ok(client.post(url, json={})) == applied

    stale = _annotate(client, article_path, "已经移除的段落", 0)
    failed = client.post(f"{article_path}/annotations/{stale['id']}/apply", json={})
    assert failed.status_code == 409
    assert failed.json()["detail"] == "未能在当前正文中定位到标注片段，请重新选中文本后添加标注"
    assert _ok(client.get(f"{article_path}/annotations"))[-1] == stale


def test_apply_all_is_sequential_and_skips_stale_or_other_variants(
    client: TestClient, article_path: str,
) -> None:
    first = "其实，我们记录了耗时。[1]"
    second = "检查样本；核对结果。[2]"
    working = f"{first}\n\n{second}"
    later = _annotate(client, article_path, second, working.index(second), "清单")
    earlier = _annotate(client, article_path, first, 0)
    stale = _annotate(client, article_path, "缺失", len(working))
    foreign = _annotate(client, article_path, second, working.index(second), "清单", "var_2")

    url = f"{article_path}/annotations/apply-all"
    result = _ok(client.post(url, json={"content_markdown": working}))
    assert result["applied_count"] == 2
    assert result["skipped_ids"] == [stale["id"]]
    markdown = result["article"]["content_markdown"]
    updated = {annotation["id"]: annotation for annotation in result["annotations"]}
    assert markdown == "我们记录了耗时。[1]\n\n- 检查样本\n- 核对结果。[2]"
    for annotation in (earlier, later):
        item = updated[annotation["id"]]
        assert item["status"] == "applied"
        assert markdown[item["start_offset"]:item["end_offset"]] == item["revised_text"]
    assert updated[foreign["id"]] == foreign
    repeated = _ok(client.post(url, json={}))
    assert repeated["applied_count"] == 0 and repeated["skipped_ids"] == [stale["id"]]

    scoped = _ok(client.post(url, json={"variant_id": "var_2", "content_markdown": working}))
    assert scoped["applied_count"] == 1
    assert scoped["article"]["selected_variant_id"] == "var_1"
    assert scoped["article"]["content_markdown"] == markdown
    assert scoped["article"]["draft_variants"][1]["content_markdown"] == (
        f"{first}\n\n- 检查样本\n- 核对结果。[2]"
    )


def test_apply_does_not_overwrite_an_edit_saved_during_revision(
    client: TestClient, article_path: str, monkeypatch: pytest.MonkeyPatch,
) -> None:
    text = "值得注意的是，这段文字会被改写。"
    replacement = "编辑在模型响应前保存了新正文。"
    _ok(client.put(article_path, json={"content_markdown": text}))
    annotation = _annotate(client, article_path, text, 0)

    class ConcurrentEditClient(MockLLMClient):
        async def revise_selection(self, **kwargs: Any) -> dict[str, str]:
            saved = await asyncio.to_thread(
                client.put, article_path, json={"content_markdown": replacement}
            )
            assert _ok(saved)["content_markdown"] == replacement
            return await super().revise_selection(**kwargs)

    monkeypatch.setattr(service, "get_llm_client", ConcurrentEditClient)
    response = client.post(f"{article_path}/annotations/{annotation['id']}/apply", json={})
    assert response.status_code == 409
    article_id = int(article_path.rsplit("/", 1)[1])
    article = _ok(client.get(f"{STUDIO}/context", params={"article_id": article_id}))["article"]
    assert article["content_markdown"] == article["draft_variants"][0]["content_markdown"] == replacement
    assert article["annotations"] == [annotation]
