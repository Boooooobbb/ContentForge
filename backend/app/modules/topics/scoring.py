"""Scientific screening strategy & scoring engine for Module 2: Topics.

Pure, side-effect-free functions (no DB / no network) so the service layer can compose
them and tests can exercise them directly:

1. ``normalize_strategy``            – validate & clamp a user screening strategy.
2. ``filter_and_balance_materials``  – window / quality / mute / dedup / per-source cap.
3. ``pregroup_materials``            – lexical pre-clustering hints for the LLM.
4. ``compute_scientific_rule_scores``– heat (independent sources) / timeliness (half-life)
                                       / relevance (boundary-safe keyword matching).
5. ``evaluate_topic_scientific``     – 6-dimension weighted composite + rationale.
6. ``select_diverse_portfolio``      – MMR-style greedy portfolio selection.
"""

from __future__ import annotations

import math
import re
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlparse

# ---------------------------------------------------------------------------
# Presets & defaults
# ---------------------------------------------------------------------------

WEIGHT_KEYS: tuple[str, ...] = (
    "heat",
    "timeliness",
    "relevance",
    "depth",
    "novelty",
    "track_record",
)

STRATEGY_PRESETS: dict[str, dict[str, Any]] = {
    "balanced": {
        "id": "balanced",
        "label": "均衡日更",
        "description": "热度、时效与 IP 契合并重，兼顾深度与新颖度，适合日常稳定更新。",
        "weights": {
            "heat": 0.22,
            "timeliness": 0.20,
            "relevance": 0.22,
            "depth": 0.14,
            "novelty": 0.14,
            "track_record": 0.08,
        },
    },
    "breaking": {
        "id": "breaking",
        "label": "热点抢发",
        "description": "时效与多源热度优先，抢占热点窗口期的第一波讨论。",
        "weights": {
            "heat": 0.26,
            "timeliness": 0.34,
            "relevance": 0.16,
            "depth": 0.08,
            "novelty": 0.12,
            "track_record": 0.04,
        },
    },
    "deep": {
        "id": "deep",
        "label": "深度原创",
        "description": "素材扎实度与 IP 契合优先，偏好多源交叉印证、可深拆的长文选题。",
        "weights": {
            "heat": 0.16,
            "timeliness": 0.10,
            "relevance": 0.24,
            "depth": 0.28,
            "novelty": 0.14,
            "track_record": 0.08,
        },
    },
    "practical": {
        "id": "practical",
        "label": "工具实操",
        "description": "偏好可落地的工具、教程与实测类选题，强调证据与历史表现。",
        "weights": {
            "heat": 0.16,
            "timeliness": 0.16,
            "relevance": 0.24,
            "depth": 0.22,
            "novelty": 0.12,
            "track_record": 0.10,
        },
    },
}

DEFAULT_SCREENING_STRATEGY: dict[str, Any] = {
    "preset": "balanced",
    "window_hours": 48,
    "max_daily_topics": 4,
    "per_source_cap": 8,
    "min_material_chars": 40,
    "novelty_lookback_days": 7,
    "focus_keywords": [],
    "mute_keywords": [],
    "weights": dict(STRATEGY_PRESETS["balanced"]["weights"]),
}

CATEGORY_HALF_LIFE_HOURS: dict[str, float] = {
    "quick_comment": 18.0,
    "opinion_clash": 36.0,
    "tool_review": 42.0,
    "deep_dive": 54.0,
}
DEFAULT_HALF_LIFE_HOURS = 36.0

_INT_BOUNDS: dict[str, tuple[int, int]] = {
    "window_hours": (6, 168),
    "max_daily_topics": (1, 10),
    "per_source_cap": (1, 50),
    "min_material_chars": (0, 500),
    "novelty_lookback_days": (1, 30),
}

_DIMENSION_LABELS: dict[str, str] = {
    "heat": "热度",
    "timeliness": "时效",
    "relevance": "IP 契合",
    "depth": "扎实度",
    "novelty": "新颖度",
    "track_record": "历史表现",
}

_REFERENCE_STATUSES = {"drafted", "published", "ignored", "selected"}
_FALLBACK_WINDOW_SIZE = 15
_DEFAULT_SOURCE_WEIGHT = 5.0
_MANUAL_SOURCE_WEIGHT = 7.0
_DEFAULT_AGE_HOURS = 12.0

_TRACKING_QUERY_PREFIXES = ("utm_", "spm", "from", "share", "ref", "fbclid", "gclid")

_CJK_RUN = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_ASCII_TOKEN = re.compile(r"[a-z0-9][a-z0-9.+#_-]*[a-z0-9+#]|[a-z0-9]")
_ASCII_BOUNDARY_TEMPLATE = r"(?<![A-Za-z0-9]){token}(?![A-Za-z0-9])"

_STOP_ASCII = {
    "the", "and", "for", "with", "from", "that", "this", "are", "was", "you", "your",
    "how", "why", "what", "new", "now", "via", "its", "has", "have", "into", "about",
    "will", "can", "not", "but", "all", "out", "more", "most", "just", "than", "then",
    "http", "https", "www", "com", "html", "amp",
}
_STOP_BIGRAMS = {
    "一个", "我们", "你们", "他们", "什么", "如何", "这个", "那个", "可以", "已经",
    "没有", "进行", "以及", "通过", "这些", "那些", "就是", "还是", "不是", "因为",
    "所以", "但是", "如果", "自己", "今天", "目前", "最新", "表示", "认为", "发现",
    "其中", "之后", "之前", "相关", "方面", "问题", "一下", "起来", "出来", "为什",
    "么样", "怎么", "聚合", "篇一", "一线", "线信", "信源", "来自", "一手", "动态",
}
_GENERIC_TAGS = {
    "ai", "人工智能", "科技", "资讯", "新闻", "热点", "快讯", "人工插队", "tech",
    "news", "其他", "rss", "日报", "早报", "周报",
}

_PERCENT_OR_UNIT = re.compile(
    r"\d+(?:\.\d+)?\s*(?:%|％|倍|亿|万|千|百万|k\b|m\b|b\b|x\b|ms\b|秒|分钟|小时|美元|元|"
    r"tokens?\b|gb\b|tb\b|fps\b|qps\b)",
    flags=re.IGNORECASE,
)
_PLAIN_NUMBER = re.compile(r"(?<![\w.])\d{2,}(?:\.\d+)?(?![\w.])")
_LINK = re.compile(r"https?://\S+", flags=re.IGNORECASE)
_BENCHMARK_TERMS = (
    "benchmark", "基准", "评测", "实测", "对比", "跑分", "sota", "数据", "报告", "论文",
    "arxiv", "github", "开源", "财报", "调研", "测试", "案例", "复现", "指标",
)
_PRACTICAL_TERMS = (
    "教程", "实操", "上手", "工具", "插件", "指南", "配置", "部署", "开源", "github",
    "cli", "mcp", "实测", "评测", "攻略", "工作流", "避坑", "清单",
)
_DEBATE_TERMS = ("争议", "争论", "反对", "质疑", "泡沫", "焦虑", "替代", "对垒", "吵", "分歧")


# ---------------------------------------------------------------------------
# Small generic helpers
# ---------------------------------------------------------------------------


def _clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def _clamp_int(value: float, low: int, high: int) -> int:
    return int(max(low, min(high, round(value))))


def _coerce_int(value: Any, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return default if math.isnan(value) or math.isinf(value) else round(value)
    if isinstance(value, str):
        try:
            parsed = float(value.strip())
        except ValueError:
            return default
        return default if math.isnan(parsed) or math.isinf(parsed) else round(parsed)
    return default


def _coerce_float(value: Any) -> float | None:
    if isinstance(value, bool) or value is None:
        return None
    try:
        parsed = float(value)
    except (TypeError, ValueError):
        return None
    if math.isnan(parsed) or math.isinf(parsed):
        return None
    return parsed


def _clean_keywords(raw: Any) -> list[str]:
    """Strip, drop empties and case-insensitive duplicates while preserving order."""
    if isinstance(raw, str):
        items: list[Any] = re.split(r"[,，;；\n]+", raw)
    elif isinstance(raw, list | tuple | set):
        items = list(raw)
    else:
        return []
    cleaned: list[str] = []
    seen: set[str] = set()
    for item in items:
        if item is None:
            continue
        token = re.sub(r"\s+", " ", str(item)).strip()
        if not token or len(token) > 64:
            continue
        key = token.casefold()
        if key in seen:
            continue
        seen.add(key)
        cleaned.append(token)
    return cleaned[:50]


def _parse_dt(value: Any) -> datetime | None:
    if value is None:
        return None
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, str) and value.strip():
        text = value.strip()
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError:
            return None
    else:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def _aware(now: datetime) -> datetime:
    return now.replace(tzinfo=UTC) if now.tzinfo is None else now.astimezone(UTC)


def _material_ingest_time(material: dict[str, Any]) -> datetime | None:
    """Timestamp used for the screening window (fetched first, then published)."""
    return _parse_dt(material.get("fetched_at")) or _parse_dt(material.get("published_at"))


def _material_event_time(material: dict[str, Any]) -> datetime | None:
    """Timestamp used for freshness decay (published first, then fetched)."""
    return _parse_dt(material.get("published_at")) or _parse_dt(material.get("fetched_at"))


def _material_body(material: dict[str, Any]) -> str:
    return str(material.get("summary") or material.get("content") or "").strip()


def _material_full_text(material: dict[str, Any]) -> str:
    return " ".join(
        [
            str(material.get("title") or ""),
            str(material.get("summary") or ""),
            str(material.get("content") or ""),
        ]
    )


def _material_tags(material: dict[str, Any]) -> list[str]:
    tags = material.get("tags") or []
    if not isinstance(tags, list | tuple):
        return []
    return [str(tag).strip() for tag in tags if str(tag).strip()]


def _material_corpus(material: dict[str, Any]) -> str:
    return " ".join(
        [
            str(material.get("title") or ""),
            str(material.get("summary") or ""),
            " ".join(_material_tags(material)),
        ]
    )


def _normalize_source_name(name: Any) -> str:
    return re.sub(r"\s+", "", str(name or "")).casefold()


def _source_key(material: dict[str, Any]) -> str:
    source_id = material.get("source_id")
    if source_id is not None and not isinstance(source_id, bool):
        return f"id:{source_id}"
    if material.get("is_manual"):
        return "manual"
    name = _normalize_source_name(material.get("source_name"))
    return f"name:{name}" if name else "unknown"


def _material_weight(
    material: dict[str, Any], source_weights: dict[int, int] | None = None
) -> float:
    source_id = material.get("source_id")
    if source_weights and isinstance(source_id, int) and source_id in source_weights:
        weight = _coerce_float(source_weights[source_id])
        if weight is not None:
            return _clamp(weight, 1.0, 10.0)
    for key in ("weight", "source_weight"):
        weight = _coerce_float(material.get(key))
        if weight is not None:
            return _clamp(weight, 1.0, 10.0)
    if material.get("is_manual") or _source_key(material) == "manual":
        return _MANUAL_SOURCE_WEIGHT
    return _DEFAULT_SOURCE_WEIGHT


def _normalize_url(url: Any) -> str:
    cleaned = str(url or "").strip()
    if not cleaned:
        return ""
    parsed = urlparse(cleaned)
    if not (parsed.scheme and parsed.netloc):
        return cleaned.rstrip("/").casefold()
    netloc = parsed.netloc.lower().removeprefix("www.")
    query_pairs = [
        (key, value)
        for key, value in parse_qsl(parsed.query, keep_blank_values=True)
        if not key.lower().startswith(_TRACKING_QUERY_PREFIXES)
    ]
    query = f"?{urlencode(sorted(query_pairs))}" if query_pairs else ""
    path = parsed.path.rstrip("/")
    return f"{netloc}{path}{query}"


def _title_fingerprint(title: Any) -> str:
    return re.sub(r"[\W_]+", "", str(title or "").strip().casefold())


def _text_features(text: str) -> set[str]:
    """Character 2-grams over CJK runs plus lowercase alphanumeric tokens."""
    lowered = (text or "").casefold()
    features: set[str] = set()
    for run in _CJK_RUN.findall(lowered):
        if len(run) == 1:
            continue
        for idx in range(len(run) - 1):
            gram = run[idx : idx + 2]
            if gram not in _STOP_BIGRAMS:
                features.add(gram)
    for token in _ASCII_TOKEN.findall(lowered):
        if len(token) < 2 or token in _STOP_ASCII or token.isdigit():
            continue
        features.add(token)
    return features


def _jaccard(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return 0.0
    union = len(left | right)
    return len(left & right) / union if union else 0.0


def _text_similarity(left: str, right: str) -> float:
    """Blend of Jaccard and overlap coefficient (robust to length mismatch)."""
    a, b = _text_features(left), _text_features(right)
    if not a or not b:
        return 0.0
    inter = len(a & b)
    jaccard = inter / len(a | b)
    overlap = inter / min(len(a), len(b))
    return round(0.6 * jaccard + 0.4 * overlap, 4)


# ---------------------------------------------------------------------------
# Strategy normalization & keyword matching
# ---------------------------------------------------------------------------


def _normalize_weights(raw: Any, fallback: dict[str, float]) -> dict[str, float]:
    merged: dict[str, float] = dict(fallback)
    if isinstance(raw, dict):
        for key in WEIGHT_KEYS:
            value = _coerce_float(raw.get(key))
            if value is not None:
                merged[key] = max(0.0, value)
    total = sum(merged.get(key, 0.0) for key in WEIGHT_KEYS)
    if total <= 0:
        merged = dict(fallback)
        total = sum(merged.values())
    return {key: merged.get(key, 0.0) / total for key in WEIGHT_KEYS}


def normalize_strategy(
    raw: dict[str, Any] | None, default_keywords: list[str]
) -> dict[str, Any]:
    """Merge a (possibly partial / dirty) strategy over defaults and validate every field."""
    source: dict[str, Any] = raw if isinstance(raw, dict) else {}

    preset = str(source.get("preset") or DEFAULT_SCREENING_STRATEGY["preset"]).strip().lower()
    if preset not in STRATEGY_PRESETS:
        preset = DEFAULT_SCREENING_STRATEGY["preset"]

    result: dict[str, Any] = {"preset": preset}
    for key, (low, high) in _INT_BOUNDS.items():
        default_value = int(DEFAULT_SCREENING_STRATEGY[key])
        result[key] = _clamp_int(_coerce_int(source.get(key), default_value), low, high)

    focus = _clean_keywords(source.get("focus_keywords"))
    mute = _clean_keywords(source.get("mute_keywords"))
    result["focus_keywords"] = focus
    result["mute_keywords"] = mute

    preset_weights = {
        key: float(value) for key, value in STRATEGY_PRESETS[preset]["weights"].items()
    }
    result["weights"] = _normalize_weights(source.get("weights"), preset_weights)
    result["effective_focus_keywords"] = focus if focus else _clean_keywords(default_keywords)
    return result


def _strategy_focus_keywords(strategy: dict[str, Any]) -> list[str]:
    effective = strategy.get("effective_focus_keywords")
    if isinstance(effective, list) and effective:
        return _clean_keywords(effective)
    return _clean_keywords(strategy.get("focus_keywords"))


def _strategy_weights(strategy: dict[str, Any]) -> dict[str, float]:
    preset = str(strategy.get("preset") or "balanced")
    fallback_src = STRATEGY_PRESETS.get(preset, STRATEGY_PRESETS["balanced"])["weights"]
    fallback = {key: float(value) for key, value in fallback_src.items()}
    return _normalize_weights(strategy.get("weights"), fallback)


@lru_cache(maxsize=512)
def _keyword_pattern(token: str) -> re.Pattern[str]:
    if token.isascii():
        return re.compile(
            _ASCII_BOUNDARY_TEMPLATE.format(token=re.escape(token)), flags=re.IGNORECASE
        )
    return re.compile(re.escape(token), flags=re.IGNORECASE)


def match_keywords_safely(corpus: str, keywords: list[str]) -> list[str]:
    """Return unique matched keywords (original spelling, input order).

    Pure-ASCII keywords use ASCII word boundaries so ``"AI"`` never matches ``"daily"``,
    ``"email"`` or ``"main"``; non-ASCII / CJK keywords use case-insensitive substrings.
    """
    text = corpus or ""
    if not text or not keywords:
        return []
    folded = text.casefold()
    matched: list[str] = []
    seen: set[str] = set()
    for raw in keywords:
        token = str(raw or "").strip()
        if not token:
            continue
        key = token.casefold()
        if key in seen:
            continue
        if token.isascii():
            hit = _keyword_pattern(token).search(text) is not None
        else:
            hit = key in folded
        if hit:
            seen.add(key)
            matched.append(token)
    return matched


# ---------------------------------------------------------------------------
# Material hygiene & source balance
# ---------------------------------------------------------------------------


def _material_quality_key(material: dict[str, Any]) -> tuple[float, int, int]:
    return (
        _material_weight(material),
        len(_material_body(material)) + len(str(material.get("content") or "")),
        1 if material.get("is_manual") else 0,
    )


def _freshness_ts(material: dict[str, Any]) -> float:
    ts = _material_ingest_time(material)
    return ts.timestamp() if ts else 0.0


def filter_and_balance_materials(
    materials: list[dict[str, Any]],
    *,
    strategy: dict[str, Any],
    now: datetime,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Window → quality → mute → dedup → per-source cap. Returns ``(kept, stats)``.

    ``stats["in_window"]`` is the size of the pool entering the hygiene steps (i.e. the
    fallback pool when ``used_fallback_window`` is true), so the funnel always satisfies
    ``in_window - filtered_* == kept``.
    """
    current = _aware(now)
    window_hours = _clamp_int(
        _coerce_int(strategy.get("window_hours"), 48), *_INT_BOUNDS["window_hours"]
    )
    min_chars = _clamp_int(
        _coerce_int(strategy.get("min_material_chars"), 40), *_INT_BOUNDS["min_material_chars"]
    )
    per_source_cap = _clamp_int(
        _coerce_int(strategy.get("per_source_cap"), 8), *_INT_BOUNDS["per_source_cap"]
    )
    mute_keywords = _clean_keywords(strategy.get("mute_keywords"))

    pool = [m for m in (materials or []) if isinstance(m, dict)]
    stats: dict[str, Any] = {
        "scanned": len(pool),
        "in_window": 0,
        "filtered_low_quality": 0,
        "filtered_muted": 0,
        "filtered_duplicate": 0,
        "filtered_source_cap": 0,
        "kept": 0,
        "used_fallback_window": False,
    }
    if not pool:
        return [], stats

    # a) time window (items without timestamps are treated as fresh)
    window_seconds = window_hours * 3600.0
    windowed: list[dict[str, Any]] = []
    for mat in pool:
        ts = _material_ingest_time(mat) or current
        if (current - ts).total_seconds() <= window_seconds:
            windowed.append(mat)
    if not windowed:
        stats["used_fallback_window"] = True
        windowed = sorted(pool, key=_freshness_ts, reverse=True)[:_FALLBACK_WINDOW_SIZE]
    stats["in_window"] = len(windowed)

    # b) low-quality stubs
    quality: list[dict[str, Any]] = []
    for mat in windowed:
        chars = len(str(mat.get("title") or "").strip()) + len(_material_body(mat))
        if chars < min_chars:
            stats["filtered_low_quality"] += 1
        else:
            quality.append(mat)

    # c) muted keywords
    unmuted: list[dict[str, Any]] = []
    for mat in quality:
        if mute_keywords and match_keywords_safely(_material_corpus(mat), mute_keywords):
            stats["filtered_muted"] += 1
        else:
            unmuted.append(mat)

    # d) dedup by canonical URL or title fingerprint, keeping the fuller / weightier copy
    deduped: list[dict[str, Any]] = []
    by_url: dict[str, int] = {}
    by_title: dict[str, int] = {}
    for mat in unmuted:
        url_key = _normalize_url(mat.get("url"))
        title_key = _title_fingerprint(mat.get("title"))
        if len(title_key) < 4:
            title_key = ""
        existing_idx = by_url.get(url_key) if url_key else None
        if existing_idx is None and title_key:
            existing_idx = by_title.get(title_key)
        if existing_idx is None:
            deduped.append(mat)
            idx = len(deduped) - 1
        else:
            stats["filtered_duplicate"] += 1
            idx = existing_idx
            if _material_quality_key(mat) > _material_quality_key(deduped[idx]):
                deduped[idx] = mat
        if url_key:
            by_url.setdefault(url_key, idx)
        if title_key:
            by_title.setdefault(title_key, idx)

    # e) per-source cap (highest weight, manual, freshest first)
    groups: dict[str, list[dict[str, Any]]] = {}
    for mat in deduped:
        groups.setdefault(_source_key(mat), []).append(mat)
    capped_ids: set[int] = set()
    for items in groups.values():
        ranked = sorted(
            items,
            key=lambda m: (
                _material_weight(m),
                1 if m.get("is_manual") else 0,
                _freshness_ts(m),
                len(_material_body(m)),
            ),
            reverse=True,
        )
        for mat in ranked[:per_source_cap]:
            capped_ids.add(id(mat))
        stats["filtered_source_cap"] += max(0, len(ranked) - per_source_cap)

    kept = [mat for mat in deduped if id(mat) in capped_ids]
    kept.sort(key=_freshness_ts, reverse=True)
    stats["kept"] = len(kept)
    return kept, stats


# ---------------------------------------------------------------------------
# Lexical pre-grouping
# ---------------------------------------------------------------------------


def _generic_tag_set(materials: list[dict[str, Any]]) -> set[str]:
    generic = set(_GENERIC_TAGS)
    if len(materials) >= 4:
        counts: dict[str, int] = {}
        for mat in materials:
            for tag in {t.casefold() for t in _material_tags(mat)}:
                counts[tag] = counts.get(tag, 0) + 1
        threshold = max(3, math.ceil(len(materials) * 0.5))
        generic.update(tag for tag, count in counts.items() if count >= threshold)
    return generic


def pregroup_materials(
    materials: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], int]:
    """Greedy single-link grouping of related stories.

    Similarity = title-weighted char-2gram / token similarity, boosted by shared
    non-generic tags. Returns annotated copies (``pregroup_id`` / ``pregroup_size``) and
    the number of groups.
    """
    items = [dict(m) for m in (materials or []) if isinstance(m, dict)]
    if not items:
        return [], 0

    generic = _generic_tag_set(items)
    title_feats = [_text_features(str(m.get("title") or "")) for m in items]
    body_feats = [
        _text_features(f"{m.get('title') or ''} {_material_body(m)[:160]}") for m in items
    ]
    tag_sets = [
        {t.casefold() for t in _material_tags(m)} - generic for m in items
    ]

    def pair_score(i: int, j: int) -> float:
        title_sim = _jaccard(title_feats[i], title_feats[j])
        a, b = title_feats[i], title_feats[j]
        if a and b:
            title_sim = 0.6 * title_sim + 0.4 * (len(a & b) / min(len(a), len(b)))
        body_sim = _jaccard(body_feats[i], body_feats[j])
        score = max(title_sim, 0.85 * body_sim)
        if tag_sets[i] & tag_sets[j]:
            score += 0.2
        return score

    threshold = 0.42
    groups: list[list[int]] = []
    for idx in range(len(items)):
        best_group, best_score = -1, 0.0
        for g_idx, members in enumerate(groups):
            score = max(pair_score(idx, other) for other in members)
            if score > best_score:
                best_group, best_score = g_idx, score
        if best_group >= 0 and best_score >= threshold:
            groups[best_group].append(idx)
        else:
            groups.append([idx])

    for g_idx, members in enumerate(groups, start=1):
        for member in members:
            items[member]["pregroup_id"] = f"G{g_idx}"
            items[member]["pregroup_size"] = len(members)
    return items, len(groups)


# ---------------------------------------------------------------------------
# Feedback & track record
# ---------------------------------------------------------------------------


def _topic_terms(topic: dict[str, Any]) -> dict[str, tuple[str, float]]:
    """Return ``{casefold_key: (display, signal_bonus)}`` for one topic."""
    terms: dict[str, tuple[str, float]] = {}
    tags: list[str] = []
    raw_tags = topic.get("tags")
    if isinstance(raw_tags, list):
        tags.extend(str(t).strip() for t in raw_tags if str(t).strip())
    texts = [str(topic.get("title") or ""), str(topic.get("one_line_summary") or "")]
    for mat in topic.get("materials") or []:
        if isinstance(mat, dict):
            tags.extend(_material_tags(mat))
            texts.append(str(mat.get("title") or ""))
    for tag in tags:
        key = tag.casefold()
        if key not in _GENERIC_TAGS and len(tag) <= 24:
            terms.setdefault(key, (tag, 1.0))
    joined = " ".join(texts)
    for token in re.findall(r"[A-Za-z][A-Za-z0-9.+#-]*[A-Za-z0-9+#]", joined):
        key = token.casefold()
        if len(token) >= 2 and key not in _STOP_ASCII and key not in _GENERIC_TAGS:
            terms.setdefault(key, (token, 0.6))
    for gram in _text_features(joined):
        if not gram.isascii():
            terms.setdefault(gram, (gram, 0.0))
    return terms


def extract_feedback_profile(topics: list[dict[str, Any]]) -> dict[str, Any]:
    """Contrast starred vs ignored topics with smoothed log-odds to find preference terms."""
    starred = [t for t in topics or [] if isinstance(t, dict) and t.get("status") == "starred"]
    ignored = [t for t in topics or [] if isinstance(t, dict) and t.get("status") == "ignored"]
    profile: dict[str, Any] = {
        "positive_terms": [],
        "negative_terms": [],
        "starred_count": len(starred),
        "ignored_count": len(ignored),
    }
    if not starred and not ignored:
        return profile

    display: dict[str, str] = {}
    bonus: dict[str, float] = {}
    pos_df: dict[str, int] = {}
    neg_df: dict[str, int] = {}
    for bucket, counter in ((starred, pos_df), (ignored, neg_df)):
        for topic in bucket:
            for key, (shown, signal) in _topic_terms(topic).items():
                counter[key] = counter.get(key, 0) + 1
                display.setdefault(key, shown)
                bonus[key] = max(bonus.get(key, 0.0), signal)

    n_pos, n_neg = len(starred), len(ignored)

    def log_odds(key: str) -> float:
        p = (pos_df.get(key, 0) + 0.5) / (n_pos + 1.0)
        q = (neg_df.get(key, 0) + 0.5) / (n_neg + 1.0)
        return math.log(p / q)

    min_support_pos = 2 if n_pos >= 4 else 1
    min_support_neg = 2 if n_neg >= 4 else 1
    scored_pos: list[tuple[float, str]] = []
    scored_neg: list[tuple[float, str]] = []
    for key in display:
        lo = log_odds(key)
        if pos_df.get(key, 0) >= min_support_pos and lo > 0.35:
            scored_pos.append((lo * (1 + pos_df[key]) + bonus[key], key))
        elif neg_df.get(key, 0) >= min_support_neg and lo < -0.35:
            scored_neg.append((-lo * (1 + neg_df[key]) + bonus[key], key))
    scored_pos.sort(key=lambda pair: (-pair[0], pair[1]))
    scored_neg.sort(key=lambda pair: (-pair[0], pair[1]))
    profile["positive_terms"] = [display[key] for _, key in scored_pos[:10]]
    profile["negative_terms"] = [display[key] for _, key in scored_neg[:10]]
    return profile


_RATING_SCORES: dict[str, float] = {"good": 90.0, "average": 65.0, "poor": 35.0}


def compute_bayesian_track_record(
    published_articles: list[tuple[int | None, str | None]],
    *,
    prior_mean: float = 65.0,
    prior_weight: float = 3.0,
) -> dict[int, int]:
    """Bayesian-shrunk mean self-rating per template, clamped to 35..98."""
    sums: dict[int, float] = {}
    counts: dict[int, int] = {}
    for row in published_articles or []:
        if not isinstance(row, tuple | list) or len(row) < 2:
            continue
        tpl_id, rating = row[0], row[1]
        if tpl_id is None or isinstance(tpl_id, bool):
            continue
        rating_value = getattr(rating, "value", rating)
        score = _RATING_SCORES.get(str(rating_value or "").strip().lower())
        if score is None:
            continue
        try:
            key = int(tpl_id)
        except (TypeError, ValueError):
            continue
        sums[key] = sums.get(key, 0.0) + score
        counts[key] = counts.get(key, 0) + 1
    prior_w = max(0.0, float(prior_weight))
    result: dict[int, int] = {}
    for key, total in sums.items():
        denom = prior_w + counts[key]
        mean = (prior_mean * prior_w + total) / denom if denom > 0 else prior_mean
        result[key] = _clamp_int(mean, 35, 98)
    return result


# ---------------------------------------------------------------------------
# Rule scores
# ---------------------------------------------------------------------------


def _source_profile(
    materials: list[dict[str, Any]], source_weights: dict[int, int]
) -> dict[str, float]:
    """Highest credibility weight per independent source."""
    profile: dict[str, float] = {}
    for mat in materials:
        key = _source_key(mat)
        weight = _material_weight(mat, source_weights)
        profile[key] = max(profile.get(key, 0.0), weight)
    return profile


def _newest_age_hours(materials: list[dict[str, Any]], now: datetime) -> float:
    current = _aware(now)
    ages = [
        max(0.0, (current - ts).total_seconds() / 3600.0)
        for ts in (_material_event_time(m) for m in materials)
        if ts is not None
    ]
    return min(ages) if ages else _DEFAULT_AGE_HOURS


def _half_life(template_category: str | None) -> float:
    return CATEGORY_HALF_LIFE_HOURS.get(str(template_category or ""), DEFAULT_HALF_LIFE_HOURS)


def _topic_corpus(title: str, summary: str, materials: list[dict[str, Any]]) -> str:
    return " ".join([title or "", summary or "", *(_material_corpus(m) for m in materials)])


def compute_scientific_rule_scores(
    *,
    title: str,
    summary: str,
    materials: list[dict[str, Any]],
    source_weights: dict[int, int],
    strategy: dict[str, Any],
    template_category: str | None,
    now: datetime,
) -> dict[str, int]:
    """Heat / timeliness / relevance (1..100) with no double-counting of age."""
    mats = [m for m in (materials or []) if isinstance(m, dict)]
    weights_map = source_weights or {}
    profile = _source_profile(mats, weights_map)
    independent = max(1, len(profile))
    avg_cred = (
        sum(profile.values()) / len(profile) if profile else _DEFAULT_SOURCE_WEIGHT
    )

    # Heat: diminishing returns on independent sources + credibility + corroboration.
    source_component = 58.0 * (1.0 - math.exp(-0.5 * independent))
    credibility_component = 2.4 * avg_cred
    corroboration = min(14.0, 5.0 * (independent - 1)) if independent >= 2 else 0.0
    echo = min(6.0, 1.5 * max(0, len(mats) - independent))
    heat = _clamp_int(8.0 + source_component + credibility_component + corroboration + echo,
                      1, 100)

    # Timeliness: exponential half-life decay by template category.
    newest_age = _newest_age_hours(mats, now)
    timeliness = _clamp_int(100.0 * (0.5 ** (newest_age / _half_life(template_category))),
                            15, 100)

    # Relevance: boundary-safe keyword hits − mute penalty + credibility bonus.
    corpus = _topic_corpus(title, summary, mats)
    focus = _strategy_focus_keywords(strategy or {})
    matched = match_keywords_safely(corpus, focus)
    if matched:
        keyword_score = min(68.0, 28.0 + 13.0 * len(matched))
    else:
        keyword_score = 18.0 if focus else 40.0
    muted = match_keywords_safely(corpus, _clean_keywords((strategy or {}).get("mute_keywords")))
    mute_penalty = min(40.0, 20.0 * len(muted))
    credibility_bonus = min(30.0, 3.0 * avg_cred)
    relevance = _clamp_int(keyword_score + credibility_bonus - mute_penalty, 15, 100)

    return {
        "heat_score": heat,
        "timeliness_score": timeliness,
        "relevance_score": relevance,
    }


def compute_novelty_score(
    *,
    title: str,
    summary: str,
    recent_reference_topics: list[dict[str, Any]],
    current_topic_id: int | None = None,
) -> tuple[int, str | None]:
    """Novelty (20..100) vs recently drafted/published/ignored/selected topics."""
    best_sim = 0.0
    best_title: str | None = None
    full_text = f"{title or ''} {summary or ''}"
    for ref in recent_reference_topics or []:
        if not isinstance(ref, dict):
            continue
        if current_topic_id is not None and ref.get("id") == current_topic_id:
            continue
        status = ref.get("status")
        status_value = str(getattr(status, "value", status) or "")
        if status_value and status_value not in _REFERENCE_STATUSES:
            continue
        ref_title = str(ref.get("title") or "").strip()
        if not ref_title:
            continue
        ref_full = f"{ref_title} {ref.get('one_line_summary') or ''}"
        sim = max(
            _text_similarity(title or "", ref_title),
            0.85 * _text_similarity(full_text, ref_full),
        )
        if sim > best_sim:
            best_sim, best_title = sim, ref_title
    novelty = _clamp_int(100.0 - 100.0 * best_sim, 20, 100)
    return novelty, (best_title if best_sim >= 0.45 else None)


# ---------------------------------------------------------------------------
# Full evaluation
# ---------------------------------------------------------------------------


def _evidence_density(materials: list[dict[str, Any]]) -> int:
    text = " ".join(_material_full_text(m) for m in materials)
    lowered = text.casefold()
    unit_hits = len(_PERCENT_OR_UNIT.findall(text))
    plain_numbers = max(0, len(_PLAIN_NUMBER.findall(text)) - unit_hits)
    inline_links = len(_LINK.findall(text))
    linked_materials = sum(1 for m in materials if str(m.get("url") or "").strip())
    bench_hits = sum(1 for term in _BENCHMARK_TERMS if term in lowered)
    raw = (
        11.0 * min(unit_hits, 6)
        + 3.0 * min(plain_numbers, 8)
        + 6.0 * min(inline_links + linked_materials, 5)
        + 7.0 * min(bench_hits, 5)
    )
    return _clamp_int(raw, 0, 100)


def _depth_score(materials: list[dict[str, Any]], independent: int, evidence: int) -> int:
    total_chars = sum(len(_material_body(m)) + len(str(m.get("content") or "")) for m in materials)
    source_component = 32.0 * (1.0 - math.exp(-0.55 * max(1, independent)))
    evidence_component = 0.34 * evidence
    richness_component = min(22.0, total_chars / 110.0)
    return _clamp_int(14.0 + source_component + evidence_component + richness_component, 1, 100)


def _feedback_adjustment(corpus: str, feedback_profile: dict[str, Any]) -> int:
    positive = match_keywords_safely(
        corpus, _clean_keywords((feedback_profile or {}).get("positive_terms"))
    )
    negative = match_keywords_safely(
        corpus, _clean_keywords((feedback_profile or {}).get("negative_terms"))
    )
    return _clamp_int(2.0 * len(positive) - 2.5 * len(negative), -8, 8)


def _score_from_topic(topic_data: dict[str, Any], key: str, fallback: int) -> int:
    value = topic_data.get(key)
    if value is None or isinstance(value, bool):
        return fallback
    parsed = _coerce_float(value)
    return fallback if parsed is None else _clamp_int(parsed, 1, 100)


def _contains_any(corpus: str, terms: tuple[str, ...]) -> bool:
    return bool(match_keywords_safely(corpus, list(terms)))


def evaluate_topic_scientific(
    *,
    topic_data: dict[str, Any],
    linked_mats: list[dict[str, Any]],
    template_category: str | None,
    track_record: int,
    strategy: dict[str, Any],
    feedback_profile: dict[str, Any],
    recent_reference_topics: list[dict[str, Any]],
    now: datetime,
) -> dict[str, Any]:
    """Six-dimension weighted evaluation with angle badge, rationale and signals."""
    strategy = strategy or {}
    mats = [m for m in (linked_mats or []) if isinstance(m, dict)]
    title = str(topic_data.get("title") or "")
    summary = str(topic_data.get("one_line_summary") or "")
    preset = str(strategy.get("preset") or "balanced")
    if preset not in STRATEGY_PRESETS:
        preset = "balanced"

    mat_source_weights: dict[int, int] = {}
    for mat in mats:
        sid = mat.get("source_id")
        weight = _coerce_float(mat.get("weight") or mat.get("source_weight"))
        if isinstance(sid, int) and weight is not None:
            mat_source_weights[sid] = int(weight)
    computed = compute_scientific_rule_scores(
        title=title,
        summary=summary,
        materials=mats,
        source_weights=mat_source_weights,
        strategy=strategy,
        template_category=template_category,
        now=now,
    )
    # Persisted rule scores win (editor overrides / manual boosts stay authoritative).
    heat = _score_from_topic(topic_data, "heat_score", computed["heat_score"])
    timeliness = _score_from_topic(topic_data, "timeliness_score", computed["timeliness_score"])
    relevance = _score_from_topic(topic_data, "relevance_score", computed["relevance_score"])

    independent = len(_source_profile(mats, mat_source_weights)) if mats else 0
    source_count = _coerce_int(topic_data.get("source_count"), 0)
    independent_for_depth = max(1, independent)
    evidence = _evidence_density(mats)
    depth = _depth_score(mats, independent_for_depth, evidence)
    novelty, similar_title = compute_novelty_score(
        title=title,
        summary=summary,
        recent_reference_topics=recent_reference_topics or [],
        current_topic_id=topic_data.get("id"),
    )
    track = _clamp_int(_coerce_float(track_record) or 65.0, 35, 98)

    corpus = _topic_corpus(title, summary, mats)
    feedback_adj = _feedback_adjustment(corpus, feedback_profile or {})
    matched_keywords = match_keywords_safely(corpus, _strategy_focus_keywords(strategy))

    weights = _strategy_weights(strategy)
    scores = {
        "heat": heat,
        "timeliness": timeliness,
        "relevance": relevance,
        "depth": depth,
        "novelty": novelty,
        "track_record": track,
    }
    weighted = sum(weights[key] * scores[key] for key in WEIGHT_KEYS)
    status = str(getattr(topic_data.get("status"), "value", topic_data.get("status")) or "")
    priority_bonus = 4 if (topic_data.get("is_manual") or status == "starred") else 0
    composite = _clamp_int(weighted + feedback_adj + priority_bonus, 1, 100)

    half_life = _half_life(template_category)
    mat_count = max(source_count, len(mats), 1)
    breaking_threshold = 78 if preset == "breaking" else 84
    deep_threshold = 68 if preset == "deep" else 74

    if template_category == "opinion_clash" or (
        template_category is None and _contains_any(corpus, _DEBATE_TERMS)
    ):
        dim, label = "debate", "高互动 · 争议观点"
        reason = f"存在正反立场张力 · IP 契合 {relevance} 分 · 新颖度 {novelty}，适合引发评论讨论"
    elif template_category == "tool_review" or (
        preset == "practical" and _contains_any(corpus, _PRACTICAL_TERMS)
    ):
        dim, label = "practical", "可落地 · 工具实操"
        reason = f"关联 {mat_count} 份实测素材 · 证据密度 {evidence} · 扎实度 {depth}，适合高收藏教程"
    elif timeliness >= breaking_threshold and (
        template_category == "quick_comment" or timeliness >= max(relevance, depth)
    ):
        dim, label = "breaking", "抢时效 · 热点快评"
        reason = (
            f"时效 {timeliness} 分（半衰期 {half_life:g}h）· {independent_for_depth} 个独立信源，"
            "趁窗口期快速抢发"
        )
    elif depth >= deep_threshold and (template_category == "deep_dive" or depth >= relevance):
        dim, label = "deep_value", "高收藏 · 深度扎实"
        reason = (
            f"{independent_for_depth} 个独立信源交叉印证 · 证据密度 {evidence} · "
            f"扎实度 {depth}，适合深拆长文"
        )
    else:
        dim, label = "ip_fit", "强契合 · IP 必写"
        reason = (
            f"IP 契合 {relevance} 分 · 模板历史表现 {track} 分，主线命中率高"
            if track >= 72
            else f"IP 契合 {relevance} 分 · 热度 {heat} 分，高度贴合定位"
        )
    if similar_title:
        reason += f"；注意与近期「{similar_title[:18]}」角度区分"

    signal_tags: list[str] = []
    if independent >= 3:
        signal_tags.append("多源交叉印证")
    if timeliness >= 85:
        signal_tags.append("黄金时效窗口")
    if evidence >= 60:
        signal_tags.append("数据证据充分")
    if novelty >= 85:
        signal_tags.append("高新颖度")
    if similar_title:
        signal_tags.append("近期已覆盖相似选题")
    if matched_keywords:
        signal_tags.append("命中关注关键词")
    if feedback_adj > 0:
        signal_tags.append("符合编辑偏好")
    elif feedback_adj < 0:
        signal_tags.append("近似历史忽略")
    if track >= 75:
        signal_tags.append("模板历史表现佳")
    if priority_bonus:
        signal_tags.append("编辑优先")

    notes = {
        "heat": f"{independent} 个独立信源 · 多源佐证递减计分",
        "timeliness": f"按 {half_life:g}h 半衰期指数衰减",
        "relevance": (
            f"命中关键词：{'、'.join(matched_keywords[:4])}" if matched_keywords else "未命中关注关键词"
        ),
        "depth": f"证据密度 {evidence} · 素材 {len(mats)} 份",
        "novelty": f"与「{similar_title[:18]}」相似" if similar_title else "近期未覆盖相似选题",
        "track_record": "模板历史发布自评（贝叶斯平滑）",
    }
    breakdown = [
        {
            "key": key,
            "label": _DIMENSION_LABELS[key],
            "score": scores[key],
            "weight": round(weights[key], 4),
            "note": notes[key],
        }
        for key in WEIGHT_KEYS
    ]

    return {
        "composite_score": composite,
        "recommendation_dimension": dim,
        "recommendation_label": label,
        "recommendation_reason": reason,
        "dimension_scores": {
            "heat": heat,
            "timeliness": timeliness,
            "relevance": relevance,
            "depth": depth,
            "track_record": track,
        },
        "scientific_signals": {
            "novelty": novelty,
            "independent_sources": independent,
            "half_life_hours": float(half_life),
            "evidence_density": evidence,
            "feedback_adjustment": feedback_adj,
            "similar_covered_title": similar_title,
            "matched_keywords": matched_keywords,
            "signal_tags": signal_tags,
            "preset": preset,
            "breakdown": breakdown,
        },
    }


# ---------------------------------------------------------------------------
# Portfolio selection
# ---------------------------------------------------------------------------


def _candidate_material_ids(candidate: dict[str, Any]) -> set[int]:
    ids: set[int] = set()
    for mid in candidate.get("material_ids") or []:
        try:
            ids.add(int(mid))
        except (TypeError, ValueError):
            continue
    for mat in candidate.get("materials") or []:
        if isinstance(mat, dict) and mat.get("id") is not None:
            try:
                ids.add(int(mat["id"]))
            except (TypeError, ValueError):
                continue
    return ids


def select_diverse_portfolio(
    candidates: list[dict[str, Any]],
    *,
    max_topics: int,
) -> list[dict[str, Any]]:
    """MMR greedy selection: quality (composite) vs redundancy (angle/material/title)."""
    pool = [c for c in (candidates or []) if isinstance(c, dict)]
    limit = min(len(pool), max(0, _coerce_int(max_topics, 0)))
    if limit <= 0:
        return []

    lam = 0.72
    feats = [_text_features(f"{c.get('title') or ''} {c.get('one_line_summary') or ''}")
             for c in pool]
    mat_ids = [_candidate_material_ids(c) for c in pool]
    quality = [_clamp(_coerce_float(c.get("composite_score")) or 0.0, 0.0, 100.0) / 100.0
               for c in pool]

    def redundancy(i: int, j: int) -> float:
        return max(_jaccard(feats[i], feats[j]), _jaccard(mat_ids[i], mat_ids[j]) * 0.9)

    remaining = list(range(len(pool)))
    remaining.sort(key=lambda i: (-quality[i], i))
    selected: list[int] = []
    angle_counts: dict[str, int] = {}
    while remaining and len(selected) < limit:
        best_idx, best_value = remaining[0], -math.inf
        for idx in remaining:
            max_red = max((redundancy(idx, s) for s in selected), default=0.0)
            angle = str(pool[idx].get("recommendation_dimension") or "ip_fit")
            angle_penalty = 0.06 * angle_counts.get(angle, 0)
            value = lam * quality[idx] - (1.0 - lam) * max_red - angle_penalty
            if value > best_value + 1e-12:
                best_idx, best_value = idx, value
        selected.append(best_idx)
        remaining.remove(best_idx)
        angle = str(pool[best_idx].get("recommendation_dimension") or "ip_fit")
        angle_counts[angle] = angle_counts.get(angle, 0) + 1
    return [pool[idx] for idx in selected]


__all__ = [
    "CATEGORY_HALF_LIFE_HOURS",
    "DEFAULT_SCREENING_STRATEGY",
    "STRATEGY_PRESETS",
    "WEIGHT_KEYS",
    "compute_bayesian_track_record",
    "compute_novelty_score",
    "compute_scientific_rule_scores",
    "evaluate_topic_scientific",
    "extract_feedback_profile",
    "filter_and_balance_materials",
    "match_keywords_safely",
    "normalize_strategy",
    "pregroup_materials",
    "select_diverse_portfolio",
]
