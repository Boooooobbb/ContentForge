"""Mathematical and API checks for the Topics screening funnel."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from threading import Barrier
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, update

from app.core.database import get_db
from app.core.models import Material, RuntimeKV, Source, TopicBriefing, utcnow
from app.main import app
from app.modules.topics import scoring, service

NOW = datetime(2026, 1, 15, 12, tzinfo=UTC)
TOPICS = "/api/v1/topics"
STRATEGY = f"{TOPICS}/strategy"
MATERIAL_TEXT = "Independent benchmark data and reproducible measurements accompany this report."


def _material(mid: int, source_id: int = 1, **overrides: Any) -> dict[str, Any]:
    return {
        "id": mid,
        "source_id": source_id,
        "source_name": f"Publisher {source_id}",
        "weight": 5,
        "fetched_at": NOW,
        "published_at": NOW,
        "is_manual": False,
        "url": f"https://example.com/{mid}",
        "tags": [],
        "title": f"Report {mid}",
        "summary": MATERIAL_TEXT,
        "content": MATERIAL_TEXT,
        **overrides,
    }


def _rule_scores(
    materials: list[dict[str, Any]], category: str = "quick_comment", title: str = ""
) -> dict[str, int]:
    return scoring.compute_scientific_rule_scores(
        title=title,
        summary="",
        materials=materials,
        source_weights={},
        strategy=scoring.normalize_strategy(None, ["AI", "MCP", "工作流"]),
        template_category=category,
        now=NOW,
    )


def test_keyword_boundaries_for_ascii_and_cjk() -> None:
    keywords = ["AI", "MCP", "工作流"]
    assert scoring.match_keywords_safely("daily email cMCP MCPServer", keywords) == []
    assert scoring.match_keywords_safely("在AI Agent中部署mcp工作流", keywords) == keywords
    assert _rule_scores([_material(1)], title="daily email")["relevance_score"] == 33
    assert _rule_scores([_material(1)], title="AI Agent 使用 MCP 工作流")["relevance_score"] == 82


@pytest.mark.parametrize(
    ("hours_ago", "quick", "deep"), [(0, 100, 100), (18, 50, 79), (36, 25, 63), (54, 15, 50)]
)
def test_freshness_uses_publication_time_and_category_half_life(
    hours_ago: int, quick: int, deep: int
) -> None:
    materials = [_material(1, published_at=NOW - timedelta(hours=hours_ago))]
    quick_scores = _rule_scores(materials)
    deep_scores = _rule_scores(materials, "deep_dive")
    assert quick_scores["timeliness_score"] == quick
    assert deep_scores["timeliness_score"] == deep
    assert quick_scores["heat_score"] == deep_scores["heat_score"] == 43


def test_flood_cap_and_independent_source_corroboration() -> None:
    flood = [_material(mid, fetched_at=NOW - timedelta(minutes=mid)) for mid in range(1, 11)]
    independent = _material(11, source_id=2, source_name=flood[0]["source_name"])
    strategy = scoring.normalize_strategy({"per_source_cap": 2}, [])
    kept, stats = scoring.filter_and_balance_materials(
        flood + [independent], strategy=strategy, now=NOW
    )
    assert [material["id"] for material in kept] == [11, 1, 2]
    assert stats["filtered_source_cap"] == 8
    assert _rule_scores(flood)["heat_score"] == 49
    assert _rule_scores([flood[0], independent])["heat_score"] == 62
    assert _rule_scores(kept)["heat_score"] == 63


def test_fallback_window_accounts_for_stubs_muted_terms_and_duplicates() -> None:
    old = NOW - timedelta(days=3)
    materials = [
        _material(1, fetched_at=old, title="FYI", summary="Short", content="Short"),
        _material(2, fetched_at=old, title="AI Agent sponsorship"),
        _material(3, fetched_at=old, title="daily email report"),
        _material(4, fetched_at=old, url="https://example.com/3?utm_source=mirror", weight=2),
    ]
    strategy = scoring.normalize_strategy({"mute_keywords": ["AI"]}, [])
    kept, stats = scoring.filter_and_balance_materials(materials, strategy=strategy, now=NOW)
    assert [material["id"] for material in kept] == [3]
    assert stats == {
        "scanned": 4,
        "in_window": 4,
        "filtered_low_quality": 1,
        "filtered_muted": 1,
        "filtered_duplicate": 1,
        "filtered_source_cap": 0,
        "kept": 1,
        "used_fallback_window": True,
    }


@pytest.mark.parametrize("status", ["drafted", "published", "ignored", "selected"])
def test_novelty_penalizes_coverage_and_excludes_the_topic_itself(status: str) -> None:
    words = {"title": "Vector indexing architecture", "summary": "Reproducible benchmarks"}
    refs = [{"id": 1, "title": words["title"], "status": status}]
    assert scoring.compute_novelty_score(**words, recent_reference_topics=refs) == (
        20,
        words["title"],
    )
    assert scoring.compute_novelty_score(
        **words, recent_reference_topics=refs, current_topic_id=1
    ) == (100, None)
    assert scoring.compute_novelty_score(
        **words, recent_reference_topics=[{**refs[0], "status": "pending"}]
    ) == (100, None)


def test_bayesian_track_record_shrinks_and_is_order_independent() -> None:
    ratings = (
        [(1, "good"), (4, "poor"), (5, None), (None, "good")]
        + [(2, "good")] * 3
        + [(3, "good")] * 6
    )
    expected = {1: 71, 2: 78, 3: 82, 4: 58}
    assert scoring.compute_bayesian_track_record(ratings) == expected
    assert scoring.compute_bayesian_track_record(list(reversed(ratings))) == expected


def test_implicit_feedback_shifts_composite_scores_in_opposite_directions() -> None:
    profile = scoring.extract_feedback_profile(
        [
            {"status": "starred", "title": "Vectorization"},
            {"status": "ignored", "title": "Celebrity"},
            {"status": "pending", "title": "Unreviewed"},
        ]
    )
    assert profile == {
        "starred_count": 1,
        "ignored_count": 1,
        "positive_terms": ["Vectorization"],
        "negative_terms": ["Celebrity"],
    }

    for title, expected in [("Vectorization", 2), ("Celebrity", -2)]:
        inputs = {
            "topic_data": {"title": title},
            "linked_mats": [],
            "template_category": None,
            "track_record": 65,
            "strategy": scoring.normalize_strategy(None, []),
            "recent_reference_topics": [],
            "now": NOW,
        }
        neutral = scoring.evaluate_topic_scientific(**inputs, feedback_profile={})
        adjusted = scoring.evaluate_topic_scientific(**inputs, feedback_profile=profile)
        assert adjusted["scientific_signals"]["feedback_adjustment"] == expected
        assert adjusted["composite_score"] == neutral["composite_score"] + expected


def test_strategy_api_validates_and_persists_partial_updates(client: TestClient) -> None:
    response = client.get(STRATEGY)
    assert response.status_code == 200
    initial = response.json()["data"]
    assert set(initial) == {"strategy", "presets", "feedback_profile", "last_run"}
    assert set(initial["strategy"]) == {
        "preset",
        "window_hours",
        "max_daily_topics",
        "per_source_cap",
        "min_material_chars",
        "novelty_lookback_days",
        "focus_keywords",
        "mute_keywords",
        "weights",
    }
    assert initial["strategy"]["preset"] == "balanced"
    assert initial["strategy"]["max_daily_topics"] == 4
    assert initial["last_run"] is None
    assert initial["feedback_profile"]["starred_count"] == 1
    assert initial["feedback_profile"]["ignored_count"] == 0
    presets = {preset["id"]: preset for preset in initial["presets"]}
    assert set(presets) == {"balanced", "breaking", "deep", "practical"}

    for invalid_patch in [
        {"preset": "unknown"},
        {"window_hours": 5},
        {"max_daily_topics": 11},
        {"per_source_cap": 0},
        {"min_material_chars": 501},
        {"novelty_lookback_days": 31},
        {"focus_keywords": ["  "]},
        {"mute_keywords": [42]},
    ]:
        assert client.put(STRATEGY, json=invalid_patch).status_code == 422
    assert client.get(STRATEGY).json()["data"] == initial

    response = client.put(
        STRATEGY,
        json={
            "preset": "deep",
            "window_hours": 72,
            "focus_keywords": ["  MCP ", "mcp", " 工作流 "],
            "mute_keywords": [" sponsor  "],
            "weights": {"depth": 0.6},
        },
    )
    assert response.status_code == 200
    updated = response.json()["data"]["strategy"]
    assert updated["weights"]["depth"] == pytest.approx(0.6 / (1 - 0.28 + 0.6))
    assert sum(updated["weights"].values()) == pytest.approx(1)
    assert updated["focus_keywords"] == ["MCP", "工作流"]
    assert updated["mute_keywords"] == ["sponsor"]
    assert updated["max_daily_topics"] == initial["strategy"]["max_daily_topics"]
    assert client.get(STRATEGY).json()["data"]["strategy"] == updated

    switched = client.put(STRATEGY, json={"preset": "breaking"}).json()["data"]["strategy"]
    assert switched == {**updated, "preset": "breaking", "weights": presets["breaking"]["weights"]}
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.get_one(RuntimeKV, "topics_screening_config").value == switched


def test_novelty_sort_respects_lookback_and_breaks_ties_by_composite_then_id(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = utcnow()
    monkeypatch.setattr(service, "utcnow", lambda: now)
    assert client.put(STRATEGY, json={"novelty_lookback_days": 2}).status_code == 200
    day = (now + timedelta(days=1)).date().isoformat()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        recent = now - timedelta(days=1)
        old = now - timedelta(days=3)
        db.add_all(
            [
                TopicBriefing(title="Vector indexing design", status="drafted", updated_at=recent),
                TopicBriefing(title="Medieval pottery", status="published", updated_at=old),
                TopicBriefing(title="Vector indexing design", briefing_date=day, heat_score=100),
                TopicBriefing(title="Microscope precision", briefing_date=day, heat_score=50),
                TopicBriefing(title="Medieval pottery", briefing_date=day, heat_score=50),
                TopicBriefing(title="Coral bleaching", briefing_date=day, heat_score=67),
            ]
        )
        db.commit()

    response = client.get(TOPICS, params={"date": day, "sort_by": "novelty"})
    assert response.status_code == 200
    topics = response.json()["data"]
    assert [topic["title"] for topic in topics] == [
        "Coral bleaching",
        "Medieval pottery",
        "Microscope precision",
        "Vector indexing design",
    ]
    signals = [topic["scientific_signals"] for topic in topics]
    assert [signal["novelty"] for signal in signals] == [100, 100, 100, 20]
    assert signals[-1]["similar_covered_title"] == "Vector indexing design"


def test_empty_body_cluster_reports_funnel_and_merges_today_matches(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = utcnow().replace(hour=6)
    day = now.date().isoformat()
    monkeypatch.setattr(service, "utcnow", lambda: now)
    title = "Vector database launch benchmark"
    yesterday = (now - timedelta(days=1)).date().isoformat()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.execute(update(TopicBriefing).values(briefing_date=yesterday))
        db.execute(update(Material).values(fetched_at=now - timedelta(days=2)))
        sources = list(db.scalars(select(Source).order_by(Source.id).limit(3)))
        for source, weight in zip(sources, [9, 7, 5], strict=True):
            source.weight = weight
        db.add_all(
            [
                TopicBriefing(title=title, status="ignored", briefing_date=day),
                TopicBriefing(title=title, status="selected", briefing_date=yesterday),
            ]
        )

        def ingest(name: str, source: Source, hours_ago: int = 1, **fields: Any) -> Material:
            timestamp = now - timedelta(hours=hours_ago)
            material = Material(
                title=name,
                source_id=source.id,
                source_name=source.name,
                fetched_at=timestamp,
                published_at=timestamp,
                **({"summary": MATERIAL_TEXT, "content": MATERIAL_TEXT * 10} | fields),
            )
            db.add(material)
            db.flush()
            return material

        first = ingest(
            "Vector database launch architecture", sources[0], url="https://example.com/vector"
        )
        second = ingest("Vector database launch performance", sources[1])
        third = ingest("Archaeologists catalog ancient pottery", sources[2])
        ingest(
            "Vector database launch syndicated", sources[1], url=first.url + "?utm_source=mirror"
        )
        ingest("Additional datacenter reporting", sources[0], hours_ago=2)
        ingest("Sponsorship press release", sources[2])
        ingest("FYI", sources[2], summary="Short", content="Short")
        first_id, second_id, third_id = first.id, second.id, third.id
        db.commit()

    class ClusterStub:
        def __init__(self) -> None:
            self.title = title
            self.ids = [first_id, second_id, first_id, 99999]
            self.calls = 0

        async def cluster_materials(
            self, materials: list[dict[str, Any]], keywords: list[str], **options: Any
        ) -> list[dict[str, Any]]:
            self.calls += 1
            assert keywords == ["Vector"]
            assert options["max_clusters"] == 1
            assert options["strategy_preset"] == "deep"
            assert options["recent_topic_titles"]
            by_id = {material["id"]: material for material in materials}
            assert set(by_id) == {first_id, second_id, third_id}
            assert by_id[first_id]["weight"] == 9
            assert len(by_id[first_id]["content"]) > 600
            assert set(by_id[first_id]) == set(_material(1)) | {"pregroup_id", "pregroup_size"}
            assert by_id[first_id]["pregroup_id"] == by_id[second_id]["pregroup_id"]
            assert by_id[first_id]["pregroup_id"] != by_id[third_id]["pregroup_id"]
            return [
                {
                    "title": self.title,
                    "material_ids": self.ids,
                    "recommended_category": "deep_dive",
                    "timeliness_score": 15,
                }
            ]

    stub = ClusterStub()
    monkeypatch.setattr(service, "get_llm_client", lambda: stub)
    assert (
        client.put(
            STRATEGY,
            json={
                "preset": "deep",
                "window_hours": 6,
                "max_daily_topics": 1,
                "per_source_cap": 1,
                "focus_keywords": ["Vector"],
                "mute_keywords": ["Sponsorship"],
            },
        ).status_code
        == 200
    )

    response = client.post(f"{TOPICS}/cluster")
    assert response.status_code == 200
    [created] = response.json()["data"]
    assert [material["id"] for material in created["materials"]] == [first_id, second_id]
    assert all("weight" not in material for material in created["materials"])
    assert created["timeliness_score"] == 99
    assert created["heat_score"] == 69
    assert created["recommended_template_category"] == "deep_dive"
    assert set(created["dimension_scores"]) == {
        "heat",
        "timeliness",
        "relevance",
        "depth",
        "track_record",
    }
    signals = created["scientific_signals"]
    assert set(signals) == {
        "novelty",
        "independent_sources",
        "half_life_hours",
        "evidence_density",
        "feedback_adjustment",
        "similar_covered_title",
        "matched_keywords",
        "signal_tags",
        "preset",
        "breakdown",
    }
    assert signals["independent_sources"] == 2
    assert signals["matched_keywords"] == ["Vector"]
    assert signals["half_life_hours"] == 54
    assert {item["key"] for item in signals["breakdown"]} == set(created["dimension_scores"]) | {
        "novelty"
    }
    assert all(
        set(item) == {"key", "label", "score", "weight", "note"} for item in signals["breakdown"]
    )

    report = client.get(STRATEGY).json()["data"]["last_run"]
    assert report == {
        "ran_at": now.isoformat(),
        "preset": "deep",
        "scanned": 7,
        "in_window": 7,
        "filtered_low_quality": 1,
        "filtered_muted": 1,
        "filtered_duplicate": 1,
        "filtered_source_cap": 1,
        "kept_for_clustering": 3,
        "pregroups_count": 2,
        "llm_clusters": 1,
        "deduped_against_today": 0,
        "created_topics": 1,
        "used_fallback_window": False,
    }

    # Half of each cluster's materials overlap, even though the title changed.
    stub.title = "Independent corroboration"
    stub.ids = [first_id, third_id]
    [merged] = client.post(f"{TOPICS}/cluster", json={}).json()["data"]
    assert merged["id"] == created["id"]
    assert merged["title"] == title
    assert merged["source_count"] == 3
    assert merged["scientific_signals"]["independent_sources"] == 3
    assert [material["id"] for material in merged["materials"]] == [first_id, second_id, third_id]

    # A case and punctuation variant still matches when its material overlap is below 50%.
    stub.title = "VECTOR Database Launch: Benchmark!"
    stub.ids = [third_id]
    [repeated] = client.post(f"{TOPICS}/cluster").json()["data"]
    assert repeated == merged
    latest = client.get(STRATEGY).json()["data"]["last_run"]
    assert latest == report | {"deduped_against_today": 1, "created_topics": 0}
    [cached] = client.post(f"{TOPICS}/cluster", json={"force_recluster": False}).json()["data"]
    assert cached == repeated
    assert stub.calls == 3
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.get_one(RuntimeKV, "topics_last_screening_run").value == latest


def test_cluster_reports_all_filtered_materials_without_calling_llm(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        service, "get_llm_client", lambda: pytest.fail("LLM called for an empty pool")
    )
    assert client.put(STRATEGY, json={"min_material_chars": 500}).status_code == 200

    response = client.post(f"{TOPICS}/cluster")
    assert response.status_code == 400
    report = client.get(STRATEGY).json()["data"]["last_run"]
    assert report["in_window"] == report["filtered_low_quality"] > 0
    assert report["kept_for_clustering"] == report["llm_clusters"] == report["created_topics"] == 0


def test_simultaneous_first_runs_create_one_topic(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = utcnow()
    monkeypatch.setattr(service, "utcnow", lambda: now)
    material = Material(
        title="Microscope calibration report",
        summary=MATERIAL_TEXT,
        is_manual=True,
        fetched_at=now,
        published_at=now,
    )
    with contextmanager(app.dependency_overrides[get_db])() as db:
        assert db.get(RuntimeKV, "topics_last_screening_run") is None
        db.add(material)
        db.flush()
        material_id = material.id
        db.commit()

    both_screened = Barrier(2, timeout=5)

    class ClusterStub:
        async def cluster_materials(self, *_: Any, **__: Any) -> list[dict[str, Any]]:
            both_screened.wait()
            return [{"title": "Microscope calibration report", "material_ids": [material_id]}]

    monkeypatch.setattr(service, "get_llm_client", ClusterStub)
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(client.post, f"{TOPICS}/cluster") for _ in range(2)]
        responses = [request.result(timeout=10) for request in requests]

    assert [response.status_code for response in responses] == [200, 200]
    [first], [second] = (response.json()["data"] for response in responses)
    assert first["id"] == second["id"]
    assert [item["id"] for item in second["materials"]] == [material_id]
    latest = client.get(STRATEGY).json()["data"]["last_run"]
    assert (latest["created_topics"], latest["deduped_against_today"]) == (0, 1)
