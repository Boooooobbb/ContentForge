"""Mathematical and API checks for the Topics screening funnel."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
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


def _prepare_hot_ranks() -> list[int]:
    from app.core.models import HotRank
    from app.core.seed import AIHOT_HOT_URL

    now = utcnow()
    with contextmanager(app.dependency_overrides[get_db])() as db:
        source = Source(name="AIHOT", source_type="rss", url=AIHOT_HOT_URL)
        db.add(source)
        db.flush()
        ids = []
        for i in range(1, 7):
            material = Material(title=f"Event {i}", summary="AI", fetched_at=now)
            db.add(material)
            db.flush()
            ids.append(material.id)
            db.add(
                HotRank(
                    source_id=source.id,
                    material_id=material.id,
                    rank=i,
                    source_count=i + 1,
                    latest="12-15 14:00",
                    synced_at=now,
                )
            )
        db.add(RuntimeKV(key=f"aihot:headlines:{source.id}", value={str(ids[0]): "First headline"}))
        db.commit()
        return ids


def test_top_four_follow_ranks_even_after_edit_and_reorder(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.models import HotRank

    ids = _prepare_hot_ranks()
    client.put(STRATEGY, json={"max_daily_topics": 1, "mute_keywords": ["AI"]})
    path = f"{TOPICS}/cluster"
    first = client.post(path).json()["data"]
    assert [t["aihot_rank"] for t in first] == [1, 2, 3, 4]
    assert [t["materials"][0]["id"] for t in first] == ids[:4]
    assert first[0]["title"] == "First headline"
    assert first[1]["aihot_source_count"] == 3
    assert all("composite_score" not in t for t in first)
    assert client.patch(
        f"{TOPICS}/{first[0]['id']}", json={"title": "Editor title", "status": "ignored"}
    ).is_success
    with contextmanager(app.dependency_overrides[get_db])() as db:
        ranks = list(db.scalars(select(HotRank).order_by(HotRank.rank)))
        ranks[0].material_id, ranks[2].material_id = ranks[2].material_id, ranks[0].material_id
        db.delete(ranks[3])
        db.commit()
    monkeypatch.setattr(
        scoring, "evaluate_topic_scientific", lambda **kw: pytest.fail("score used")
    )
    updated = client.post(path).json()["data"]
    assert [t["id"] for t in updated] == [first[i]["id"] for i in [2, 1, 0]]
    assert updated[2]["title"] == "Editor title"
    assert updated[2]["status"] == "ignored"
    assert len(client.get(TOPICS, params={"sort_by": "recent"}).json()["data"]) > 4


def test_rank_refresh_failure_and_expiry(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.core.models import HotRank

    _prepare_hot_ranks()

    async def fail_fetch(*args):
        return {"fetch_mode": "failed", "error_message": "offline"}

    monkeypatch.setattr(service.sources, "fetch_source", fail_fetch)
    path = f"{TOPICS}/cluster"
    assert client.post(path, json={"refresh": True}).status_code == 502
    assert len(client.post(path).json()["data"]) == 4
    with contextmanager(app.dependency_overrides[get_db])() as db:
        db.execute(update(HotRank).values(synced_at=utcnow() - timedelta(days=1)))
        db.commit()
    assert client.post(path).json()["data"] == []


def test_concurrent_hot_topics_are_idempotent(client: TestClient) -> None:
    _prepare_hot_ranks()
    with ThreadPoolExecutor(max_workers=2) as executor:
        requests = [executor.submit(client.post, f"{TOPICS}/cluster") for _ in range(2)]
        responses = [req.result(timeout=10) for req in requests]
    left, right = [[t["id"] for t in r.json()["data"]] for r in responses]
    assert left == right
    assert len(set(left)) == 4
