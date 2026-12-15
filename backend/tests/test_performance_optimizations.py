"""Tests verifying backend payload slimming, lite mode, and StateStore caching."""

from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from app.modules.sources import state_store


def test_sources_materials_include_content_toggle_and_detail(client: TestClient) -> None:
    """List materials can omit 12k content while keeping content_length and detail endpoint."""
    res_lite = client.get("/api/v1/sources/materials", params={"include_content": "false"})
    assert res_lite.status_code == 200
    lite_items = res_lite.json()["data"]
    assert len(lite_items) > 0

    first = lite_items[0]
    assert first["content"] == ""
    assert first["content_length"] >= 0

    # Full detail endpoint still returns complete material content
    detail = client.get(f"/api/v1/sources/materials/{first['id']}")
    assert detail.status_code == 200
    detail_data = detail.json()["data"]
    assert detail_data["id"] == first["id"]
    assert len(detail_data["content"]) == first["content_length"]


def test_sources_materials_sql_hours_and_q_filter_compat(client: TestClient) -> None:
    """Search q matches material content even when include_content=false omits payload text."""
    res_create = client.post(
        "/api/v1/sources/materials/manual",
        json={
            "title": "轻量搜索测试标题",
            "url": "",
            "content": "这是一段包含独特暗号 PerfTokenXYZ987 的长正文内容，用于验证检索。",
            "summary": "简短摘要",
            "tags": ["测试"],
            "create_topic_directly": False,
        },
    )
    assert res_create.status_code == 200
    mat = res_create.json()["data"]["material"]
    assert "PerfTokenXYZ987" in mat["content"]

    res_search = client.get(
        "/api/v1/sources/materials",
        params={"q": "PerfTokenXYZ987", "include_content": "false"},
    )
    assert res_search.status_code == 200
    hits = res_search.json()["data"]
    assert any(item["id"] == mat["id"] for item in hits)
    matched = next(item for item in hits if item["id"] == mat["id"])
    assert matched["content"] == ""
    assert matched["content_length"] == len(mat["content"])


def test_sources_health_summary_includes_total_materials(client: TestClient) -> None:
    summary = client.get("/api/v1/sources/health-summary")
    assert summary.status_code == 200
    data = summary.json()["data"]
    assert isinstance(data["total_materials"], int)
    assert data["total_materials"] >= 1


def test_topics_include_content_false_preserves_scores_and_lite_mode(
    client: TestClient,
) -> None:
    """include_content=false must keep composite/dimension scores identical to full response."""
    full_res = client.get("/api/v1/topics", params={"sort_by": "balanced"})
    slim_res = client.get(
        "/api/v1/topics",
        params={"sort_by": "balanced", "include_content": "false"},
    )
    assert full_res.status_code == 200
    assert slim_res.status_code == 200

    full_items = full_res.json()["data"]
    slim_items = slim_res.json()["data"]
    assert len(full_items) == len(slim_items) and len(full_items) > 0

    for full_item, slim_item in zip(full_items, slim_items, strict=True):
        assert full_item["id"] == slim_item["id"]
        assert full_item["composite_score"] == slim_item["composite_score"]
        assert full_item["dimension_scores"] == slim_item["dimension_scores"]
        for mat in slim_item["materials"]:
            assert mat["content"] == ""
            assert isinstance(mat["content_length"], int)

    lite_res = client.get("/api/v1/topics", params={"lite": "true"})
    assert lite_res.status_code == 200
    lite_items = lite_res.json()["data"]
    assert len(lite_items) == len(full_items)
    assert all(item["materials"] == [] and item["title"] for item in lite_items)


def test_articles_list_and_weekly_review_include_content_false_and_limit(
    client: TestClient,
) -> None:
    full = client.get("/api/v1/articles")
    slim = client.get("/api/v1/articles", params={"include_content": "false", "limit": 1})
    assert full.status_code == 200 and slim.status_code == 200

    full_data = full.json()["data"]
    slim_data = slim.json()["data"]
    assert len(slim_data["items"]) <= 1
    if slim_data["items"]:
        item = slim_data["items"][0]
        assert item["content_markdown"] == ""
        assert item["citations"] == []
    assert slim_data["meta"]["published_count"] == full_data["meta"]["published_count"]

    review = client.get("/api/v1/articles/weekly-review", params={"include_content": "false"})
    assert review.status_code == 200
    for grp in review.json()["data"]:
        for art in grp["articles"]:
            assert art["content_markdown"] == ""


def test_studio_context_bundles_image_config_and_images(client: TestClient) -> None:
    arts = client.get("/api/v1/articles").json()["data"]["items"]
    article_id = arts[0]["id"] if arts else None
    params = {"include_recent_content": "false"}
    if article_id is not None:
        params["article_id"] = str(article_id)

    ctx_res = client.get("/api/v1/studio/context", params=params)
    assert ctx_res.status_code == 200
    ctx = ctx_res.json()["data"]
    assert isinstance(ctx["image_config"], dict)
    assert "mode" in ctx["image_config"]
    assert isinstance(ctx["images"], list)

    # Linked / cited materials still carry content when available
    if ctx["topic"] and ctx["topic"]["materials"]:
        linked_id = ctx["topic"]["materials"][0]["id"]
        matched = next(m for m in ctx["available_materials"] if m["id"] == linked_id)
        assert matched["content"] == ctx["topic"]["materials"][0]["content"]


def test_state_store_cache_reset_and_file_mode_unaffected(
    tmp_path: Path, monkeypatch: object
) -> None:
    state_file = tmp_path / "sources_state.json"
    monkeypatch.setenv("SOURCES_STATE_FILE", str(state_file))  # type: ignore[attr-defined]
    state_store.clear_cache()

    first = state_store.load_state()
    assert first["scheduler"]["enabled"] is False

    # External modification on file-backed test state should be reflected immediately
    updated = {
        **first,
        "scheduler": {
            **first["scheduler"],
            "enabled": True,
            "last_run_at": (datetime.now(UTC) - timedelta(minutes=1)).isoformat(),
        },
    }
    state_file.write_text(json.dumps(updated), encoding="utf-8")
    second = state_store.load_state()
    assert second["scheduler"]["enabled"] is True
