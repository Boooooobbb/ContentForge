"""Deterministic post-generation draft quality auditor for ContentForge."""

from __future__ import annotations

import re
from typing import Any

from app.core.prompts import AI_CLICHE_PHRASES, AI_CLICHE_REGEXES, LENGTH_PRESETS

_CITATION_RE = re.compile(
    r"^ {0,3}(?P<fence>`{3,}|~{3,})[^\n]*\n"
    r"[\s\S]*?(?:^ {0,3}(?P=fence)[`~]*[ \t]*\r?$|\Z)"
    r"|^ {0,3}\[\d+\]:[^\n]*|`+[^`\n]+`+|(?<![\\\[])\[(?P<ref>\d+)\](?!\()",
    re.MULTILINE,
)
_PLACEHOLDER_RE = re.compile(r"【[^】\n]{1,30}】")
_TEMPLATE_LEAK_RE = re.compile(
    r"^(?:>\s*模板骨架\s*[:：]|(?:#{1,6}[ \t]+)?(?:论点位|Slot)[ \t]*\d+)|【待补充事实素材】",
    re.MULTILINE | re.IGNORECASE,
)
_TRAILING_TRACE_RE = re.compile(
    r"(?:^-{3,}[ \t]*\r?\n+)?^(?:#{1,6}[ \t]*|\*{2}|(?=[^\n]{2,10}[：:][ \t]*$))"
    r"(?:参考素材溯源|参考素材来源|参考来源|参考资料|引用来源|资料来源|来源)"
    r"(?:\*{2})?[ \t]*[:：]?[ \t]*(?:\r?\n|$)",
    re.MULTILINE,
)
_H2_RE = re.compile(r"^##[ \t]+(.+)$", re.MULTILINE)
_LIST_LINE_RE = re.compile(r"^(?:[-*+]|\d+\.)\s+", re.MULTILINE)
_BOLD_RE = re.compile(r"\*\*[^*\n]+\*\*")
_IMAGE_LINE_RE = re.compile(r"^!\[[^\]]*\]\([^)]+\)$")
_HR_LINE_RE = re.compile(r"^(?:-{3,}|\*{3,})$")
_PROSE_FRAMES = (
    ("多段以“这意味着”开头", re.compile(r"^这意味着")),
    ("多段以“说白了”开头", re.compile(r"^说白了")),
    ("反复用“不是……而是……”", re.compile(r"不是[^。？！?!；\n]{1,45}而是")),
    ("反复用“真正……的是……”", re.compile(r"真正[^，。？！?!；\n]{1,18}的是")),
)
_CJK_PUNCT_OR_CLOSE = set("。，！？；：、）》」』.,!?;:)")

_DIMENSION_WEIGHTS: tuple[tuple[str, float], ...] = (
    ("anti_ai_cliche", 0.20),
    ("citation_grounding", 0.22),
    ("structure_fit", 0.18),
    ("mobile_readability", 0.16),
    ("voice_compliance", 0.12),
    ("headline_craft", 0.12),
)

_VIEWPOINT_STOPWORDS = frozenset(
    {
        "我们",
        "他们",
        "自己",
        "这个",
        "那个",
        "不是",
        "而是",
        "可以",
        "就是",
        "进行",
        "一个",
        "一种",
        "因为",
        "所以",
        "如果",
        "虽然",
        "但是",
        "以及",
        "或者",
        "应该",
        "需要",
        "通过",
        "关于",
    }
)


def _clean_tokens(forbidden_words: list[str] | None) -> list[str]:
    return [str(word).strip() for word in (forbidden_words or []) if str(word).strip()]


def _sanitize_no_forbidden(text: str, forbidden_tokens: list[str]) -> str:
    """Scrub any forbidden tokens from emitted diagnostics text so none can leak."""
    if not text or not forbidden_tokens:
        return text
    pattern = re.compile(
        "|".join(re.escape(token) for token in sorted(forbidden_tokens, key=len, reverse=True)),
        flags=re.IGNORECASE,
    )
    while True:
        cleaned = re.sub(r"[ \t]{2,}", " ", pattern.sub("", text)).strip()
        if cleaned == text:
            return cleaned
        text = cleaned


def _overlaps_forbidden(candidate: str, forbidden_tokens: list[str]) -> bool:
    lowered = candidate.lower()
    return any(token.lower() in lowered for token in forbidden_tokens)


def count_forbidden_hits(texts: list[str], forbidden_words: list[str]) -> int:
    """Count total case-insensitive occurrences of forbidden words across texts."""
    tokens = _clean_tokens(forbidden_words)
    if not tokens or not texts:
        return 0
    pattern = re.compile(
        "|".join(re.escape(token) for token in sorted(tokens, key=len, reverse=True)),
        flags=re.IGNORECASE,
    )
    return sum(len(pattern.findall(str(text))) for text in texts if text)


def _citation_matches(text: str) -> list[tuple[re.Match[str], int]]:
    return [(match, int(match["ref"])) for match in _CITATION_RE.finditer(text) if match["ref"]]


def strip_invalid_citations(text: str, max_ref: int) -> tuple[str, list[int]]:
    """Remove out-of-range [k] citation markers while preserving valid Markdown verbatim."""
    if not text or max_ref <= 0:
        return text, []

    return _remove_markers(text, max_ref)


def without_sources(text: str) -> str:
    """Render generated copy without the internal evidence markers or bibliography."""
    return _remove_markers(strip_trace_footer(text), 0)[0].strip()


def _remove_markers(text: str, max_ref: int) -> tuple[str, list[int]]:
    invalid_matches = [
        (match, ref) for match, ref in _citation_matches(text) if not 1 <= ref <= max_ref
    ]
    if not invalid_matches:
        return text, []

    invalid_refs = sorted({ref for _, ref in invalid_matches})

    # Merge contiguous invalid citation blocks (e.g., [9][10]) before cleaning spot spaces.
    spans: list[tuple[int, int]] = []
    for match, _ in invalid_matches:
        start, end = match.span()
        if spans and spans[-1][1] == start:
            spans[-1] = (spans[-1][0], end)
        else:
            spans.append((start, end))

    result = text
    for start, end in reversed(spans):
        left = result[:start]
        right = result[end:]
        left_last = left[-1:] if left else ""
        right_first = right[:1] if right else ""

        if left_last in (" ", "\t") and right_first in (" ", "\t"):
            right = right[1:]
        elif left_last in (" ", "\t") and (
            not right_first or right_first in ("\r", "\n") or right_first in _CJK_PUNCT_OR_CLOSE
        ):
            left = re.sub(r"[ \t]+$", "", left)
        elif (not left_last or left_last == "\n") and right_first in (" ", "\t"):
            right = right.lstrip(" \t")

        result = left + right

    return result, invalid_refs


def strip_trace_footer(markdown: str) -> str:
    for heading in _TRAILING_TRACE_RE.finditer(markdown):
        if any(
            match["fence"] and match.start() <= heading.start() < match.end()
            for match in _CITATION_RE.finditer(markdown)
        ):
            continue
        return markdown[: heading.start()].strip()
    return markdown.strip()


def _extract_paragraphs(body: str) -> list[str]:
    """Extract substantive prose/list blocks, excluding headings, hrs, images, and meta quotes."""
    paragraphs: list[str] = []
    for raw_block in re.split(r"\n\s*\n", body.strip()):
        kept_lines: list[str] = []
        for raw_line in raw_block.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if line.startswith("#") or _HR_LINE_RE.match(line) or _IMAGE_LINE_RE.match(line):
                continue
            if line.startswith(">") and _TEMPLATE_LEAK_RE.match(line):
                continue
            if _LIST_LINE_RE.match(line) and kept_lines:
                paragraphs.append("\n".join(kept_lines))
                kept_lines = []
            kept_lines.append(line)
        if kept_lines:
            paragraphs.append("\n".join(kept_lines))
    return paragraphs


def _non_ws_len(text: str) -> int:
    return len(re.sub(r"\s+", "", text))


def _extract_meaningful_terms(text: str) -> set[str]:
    lowered = text.lower()
    terms: set[str] = {
        tok for tok in re.findall(r"[a-z0-9][a-z0-9.+#-]*", lowered) if len(tok) >= 2
    }
    for run in re.findall(r"[\u4e00-\u9fff]+", lowered):
        for i in range(len(run) - 1):
            gram = run[i : i + 2]
            if gram not in _VIEWPOINT_STOPWORDS:
                terms.add(gram)
    return terms


def _viewpoint_integrated(personal_viewpoint: str, text_blob: str) -> bool:
    vp = personal_viewpoint.strip()
    if not vp:
        return True
    vp_terms = _extract_meaningful_terms(vp)
    if not vp_terms:
        return True
    body_terms = _extract_meaningful_terms(text_blob)
    matched = vp_terms & body_terms
    return len(matched) >= 2 or (len(matched) / len(vp_terms)) >= 0.25


def _detect_cliches(
    text: str, forbidden_tokens: list[str]
) -> tuple[list[str], int]:
    matches: list[tuple[int, int, str]] = []

    for phrase in AI_CLICHE_PHRASES:
        if _overlaps_forbidden(phrase, forbidden_tokens):
            continue
        matches.extend(
            (match.start(), match.end(), phrase) for match in re.finditer(re.escape(phrase), text)
        )

    for label, pattern in AI_CLICHE_REGEXES:
        if _overlaps_forbidden(label, forbidden_tokens):
            continue
        matches.extend(
            (match.start(), match.end(), label)
            for match in pattern.finditer(text)
            if not _overlaps_forbidden(match.group(0), forbidden_tokens)
        )

    hits: dict[str, None] = {}
    total_occurrences = 0
    last_end = 0
    for start, end, label in sorted(matches, key=lambda match: (match[0], -match[1])):
        if start >= last_end:
            last_end = end
            total_occurrences += 1
            hits[label] = None
    return list(hits)[:8], total_occurrences


def _repeated_frames(body: str, forbidden_tokens: list[str]) -> list[str]:
    # A single contrast can be precise. Flag a pattern only across distinct prose
    # paragraphs, excluding Markdown examples, lists and quoted passages.
    prose = [
        paragraph.replace("**", "")
        for paragraph in _extract_paragraphs(_CITATION_RE.sub("", body))
        if not paragraph.startswith((">", "“", "「")) and not _LIST_LINE_RE.match(paragraph)
    ]
    return [
        label for label, pattern in _PROSE_FRAMES
        if not _overlaps_forbidden(label, forbidden_tokens)
        and sum(bool(pattern.search(paragraph)) for paragraph in prose) >= 3
    ]


def _clamp_score(value: float) -> int:
    return max(0, min(100, round(value)))


def _grade_for(score: int) -> str:
    if score >= 92:
        return "A+"
    if score >= 84:
        return "A"
    if score >= 72:
        return "B"
    return "C"


def _safe_positive_int(value: Any, fallback: int) -> int:
    try:
        parsed = int(value)
        return parsed if parsed > 0 else fallback
    except (TypeError, ValueError):
        return fallback


def evaluate_draft_quality(
    *,
    title: str,
    title_options: list[str],
    outline: list[str],
    content_markdown: str,
    citations: list[dict[str, Any]],
    template: dict[str, Any] | None = None,
    personal_viewpoint: str = "",
    length_preset: str = "standard",
    forbidden_hits_scrubbed: int = 0,
    generation_audit: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Audit a generated or edited draft across 6 editorial quality dimensions."""
    tpl = template or {}
    forbidden_tokens = _clean_tokens(tpl.get("forbidden_words"))
    clean_title = str(title or "").strip()
    clean_options = [str(opt).strip() for opt in (title_options or []) if str(opt).strip()]
    clean_outline = [str(item).strip() for item in (outline or []) if str(item).strip()]
    raw_markdown = str(content_markdown or "")
    body = strip_trace_footer(raw_markdown)
    # Image URLs and credits are not prose and should not change length or citation scores.
    body = "\n".join(line for line in body.split("\n") if not _IMAGE_LINE_RE.match(line.strip()))
    scrubbed_count = max(0, int(forbidden_hits_scrubbed or 0))
    viewpoint = str(personal_viewpoint or "").strip()

    char_count = _non_ws_len(body)
    paragraphs = _extract_paragraphs(body)
    paragraph_lengths = [_non_ws_len(p) for p in paragraphs]
    paragraph_count = len(paragraphs)
    avg_paragraph_chars = (
        round(sum(paragraph_lengths) / paragraph_count) if paragraph_count else 0
    )
    max_paragraph_chars = max(paragraph_lengths) if paragraph_lengths else 0

    # Citation grounding metrics
    citation_dicts = [c for c in (citations or []) if isinstance(c, dict)]
    expected_refs = sorted(
        {
            _safe_positive_int(c.get("ref_index"), idx)
            for idx, c in enumerate(citation_dicts, start=1)
        }
    )
    valid_ref_set = set(expected_refs)
    found_refs = [ref for _, ref in _citation_matches(body)]
    if valid_ref_set:
        cited_refs = sorted({ref for ref in found_refs if ref in valid_ref_set})
        invalid_refs = sorted({ref for ref in found_refs if ref not in valid_ref_set})
        citation_coverage = round(len(cited_refs) / len(valid_ref_set), 2)
    else:
        cited_refs = []
        invalid_refs = sorted(set(found_refs))
        citation_coverage = 0.0

    # Clichés, template leaks, and unreplaced placeholders
    headlines = list(dict.fromkeys([clean_title, *clean_options]))
    cliche_hits, total_cliche_occurrences = _detect_cliches("\n".join([*headlines, body]), forbidden_tokens)
    repeated_frames = _repeated_frames(body, forbidden_tokens)
    cliche_hits = [*repeated_frames, *cliche_hits][:8]
    remaining_forbidden_body = count_forbidden_hits([body], forbidden_tokens)
    remaining_forbidden_titles = count_forbidden_hits(
        [clean_title, *clean_options], forbidden_tokens
    )
    remaining_forbidden_total = (
        remaining_forbidden_body + remaining_forbidden_titles
        + count_forbidden_hits(clean_outline, forbidden_tokens)
    )

    leaks = _TEMPLATE_LEAK_RE.findall(body)
    body_placeholders = _PLACEHOLDER_RE.findall(body)
    title_placeholders = _PLACEHOLDER_RE.findall(f"{clean_title}\n" + "\n".join(clean_options))
    has_raw_brackets = any("【" in t or "】" in t for t in (clean_title, *clean_options))

    # 1. anti_ai_cliche
    anti_ai_score = 100
    anti_ai_score -= min(60, total_cliche_occurrences * 10)
    anti_ai_score -= min(30, len(repeated_frames) * 15)
    if len(cliche_hits) > 2:
        anti_ai_score -= (len(cliche_hits) - 2) * 4
    anti_ai_score -= min(30, scrubbed_count * 8)
    anti_ai_score -= min(40, remaining_forbidden_total * 20)
    anti_ai_score -= min(24, len(leaks) * 12)
    anti_ai_score -= min(20, len(body_placeholders) * 10)
    anti_ai_score = _clamp_score(anti_ai_score)
    if not (cliche_hits or scrubbed_count or remaining_forbidden_total or leaks or body_placeholders):
        anti_ai_note = "未检出常见套话、反复使用的句式或模板禁用词。"
    else:
        parts: list[str] = []
        if cliche_hits:
            parts.append(f"检出 {len(cliche_hits)} 类套话或重复句式")
        if scrubbed_count or remaining_forbidden_total:
            parts.append("存在触发模板禁用词风险")
        if leaks or body_placeholders:
            parts.append("正文残留模板提示符或占位符")
        anti_ai_note = "，".join(parts) + "，建议改写为具体事实与动作。"

    # 2. citation_grounding
    if not valid_ref_set:
        cite_score = _clamp_score(35 - len(invalid_refs) * 15)
        cite_note = "当前未关联可核验素材，缺少一手溯源支撑。"
    else:
        cited_para_count = sum(
            1
            for para in paragraphs
            if any(ref in valid_ref_set for _, ref in _citation_matches(para))
        )
        factual_denominator = max(1, paragraph_count - (1 if paragraph_count >= 3 else 0))
        para_ratio = min(1.0, cited_para_count / factual_denominator) if paragraph_count else 0.0
        cite_score = 55 * citation_coverage + 45 * para_ratio - len(invalid_refs) * 15
        cite_score = _clamp_score(cite_score)
        if invalid_refs:
            cite_note = (
                f"已引用 {len(cited_refs)}/{len(valid_ref_set)} 条素材，"
                f"但存在越界编号 {invalid_refs}，需核对删除。"
            )
        elif citation_coverage >= 0.8 and para_ratio >= 0.65:
            cite_note = (
                f"已覆盖 {len(cited_refs)}/{len(valid_ref_set)} 条素材，"
                "多数核心段落有素材支持。"
            )
        else:
            cite_note = (
                f"当前覆盖 {len(cited_refs)}/{len(valid_ref_set)} 条素材，"
                "部分核心段落的事实依据待核对。"
            )

    # The published body has no markers. Preserve the generation-time evidence audit
    # on saves and variant switches instead of scoring the clean copy as unsupported.
    if generation_audit and valid_ref_set and not found_refs:
        grounding = next(
            (d for d in generation_audit.get("dimensions", []) if d["key"] == "citation_grounding"),
            None,
        )
        if grounding:
            cited_refs = sorted(set(generation_audit.get("cited_refs", [])) & valid_ref_set)
            citation_coverage = round(len(cited_refs) / len(valid_ref_set), 2)
            cite_score = grounding["score"]
            cite_note = f"起草时使用 {len(cited_refs)}/{len(valid_ref_set)} 条素材，修改后请核对事实。"

    # 3. structure_fit
    h2_headings = _H2_RE.findall(body)
    expected_slots = len(tpl.get("argument_slots") or [])
    target_h2 = max(2, min(expected_slots, 3)) if expected_slots else 2
    vp_ok = _viewpoint_integrated(viewpoint, f"{clean_title}\n{body}")

    struct_score = 42 if char_count >= 120 else 18
    if len(h2_headings) >= target_h2:
        struct_score += 26
    elif len(h2_headings) >= 1:
        struct_score += 14
    if len(clean_outline) >= 3:
        struct_score += 12
    elif len(clean_outline) >= 1:
        struct_score += 6
    if not leaks:
        struct_score += 12
    else:
        struct_score -= min(24, len(leaks) * 12)
    struct_score += 8 if vp_ok else 0
    struct_score = _clamp_score(struct_score)

    if struct_score >= 88:
        struct_note = f"含 {len(h2_headings)} 个清晰二级小节，模板推进骨架与内容融合自然。"
    elif leaks:
        struct_note = "正文残留模板元信息或占位标签，需改写为自然小节表达。"
    elif not vp_ok:
        struct_note = "小节结构完整，但个人核心观点在正文中落点偏弱。"
    else:
        struct_note = f"当前仅 {len(h2_headings)} 个二级小节，建议按模板推进逻辑拆清结构层次。"

    # 4. mobile_readability
    length_cfg = LENGTH_PRESETS.get(
        str(length_preset or "standard").strip().lower(),
        LENGTH_PRESETS["standard"],
    )
    word_min, word_max = length_cfg["word_range"]
    wall_paragraphs = sum(1 for length in paragraph_lengths if length > 220)
    has_list_or_bold = bool(_LIST_LINE_RE.search(body) or _BOLD_RE.search(body))
    bold_count = len(_BOLD_RE.findall(body))

    if paragraph_count == 0 or char_count < 80:
        read_score = 25
        read_note = "正文内容过短，尚未形成适合手机端阅读的段落节奏。"
    else:
        read_score = 100
        if avg_paragraph_chars > 200:
            read_score -= 28
        elif avg_paragraph_chars > 155:
            read_score -= 14
        elif avg_paragraph_chars < 30:
            read_score -= 10

        read_score -= min(36, wall_paragraphs * 12)
        if wall_paragraphs == 0 and max_paragraph_chars > 170:
            read_score -= 6

        if char_count < int(word_min * 0.25):
            read_score -= 28
        elif char_count < int(word_min * 0.45):
            read_score -= 18
        elif char_count < int(word_min * 0.75):
            read_score -= 8
        elif char_count > int(word_max * 1.4):
            read_score -= 12

        if char_count >= 500 and not has_list_or_bold:
            read_score -= 8
        if bold_count > 10:
            read_score -= 8
        read_score = _clamp_score(read_score)

        if read_score >= 88:
            read_note = (
                f"共 {paragraph_count} 段、均长 {avg_paragraph_chars} 字，适配手机竖屏快速扫读。"
            )
        elif wall_paragraphs > 0 or avg_paragraph_chars > 155:
            read_note = (
                f"最长段落达 {max_paragraph_chars} 字（均 {avg_paragraph_chars} 字），"
                "手机端阅读偏闷，建议拆短。"
            )
        else:
            read_note = (
                f"全篇约 {char_count} 字，与「{length_cfg['label']}」目标篇幅"
                f"（{word_min}–{word_max} 字）存在偏差。"
            )

    # 5. voice_compliance
    excl_total = clean_title.count("!") + clean_title.count("！") + body.count("!") + body.count("！")
    title_excl = clean_title.count("!") + clean_title.count("！")
    hedging_hits = sum(body.count(tok) for tok in ("见仁见智", "各有优劣", "无法简单判断"))

    voice_score = 100
    voice_score -= min(50, remaining_forbidden_total * 25)
    voice_score -= min(24, scrubbed_count * 8)
    if excl_total > 5:
        voice_score -= min(24, (excl_total - 5) * 4)
    if title_excl >= 2:
        voice_score -= 10
    voice_score -= min(16, hedging_hits * 8)
    if not vp_ok:
        voice_score -= 12
    voice_score = _clamp_score(voice_score)

    if remaining_forbidden_total or scrubbed_count:
        voice_note = "检测到模板禁用词触发记录，需人工复核替换处语境是否顺滑。"
    elif not vp_ok:
        voice_note = "正文未充分展开所输入的个人判断，建议在开篇或结论段点明立场。"
    elif voice_score >= 88:
        voice_note = "语气克制稳健、无模板禁用词残留，立场表达清晰。"
    else:
        voice_note = "存在感叹号偏多或和稀泥表述，建议用确定事实收紧语气。"

    # 6. headline_craft
    unique_options = list(dict.fromkeys(clean_options))
    title_len = len(clean_title)
    title_questions = clean_title.count("?") + clean_title.count("？")

    head_score = 100
    if title_len < 6:
        head_score -= 45
    elif title_len < 10 or title_len > 42:
        head_score -= 12
    if title_placeholders or has_raw_brackets:
        head_score -= 30
    if len(unique_options) < 3:
        head_score -= (3 - len(unique_options)) * 10
    if title_excl >= 2:
        head_score -= 12
    if title_questions >= 3:
        head_score -= 10
    if remaining_forbidden_titles > 0:
        head_score -= 25
    head_score = _clamp_score(head_score)

    if head_score >= 88:
        head_note = f"主标题 {title_len} 字且提供 {len(unique_options)} 条差异化备选，无占位符残留。"
    elif title_placeholders or has_raw_brackets:
        head_note = "标题或备选方案仍残留【】模板占位符，发布前务必填实。"
    elif len(unique_options) < 3:
        head_note = f"仅 {len(unique_options)} 条有效不重复标题，建议补足 3 种切口供对比。"
    else:
        head_note = "标题长度或标点情绪偏重，建议精简至 12–32 字并减少感叹号。"

    dimensions: list[dict[str, Any]] = [
        {"key": "anti_ai_cliche", "label": "去 AI 味", "score": anti_ai_score, "note": anti_ai_note},
        {
            "key": "citation_grounding",
            "label": "素材溯源",
            "score": cite_score,
            "note": cite_note,
        },
        {"key": "structure_fit", "label": "骨架融合", "score": struct_score, "note": struct_note},
        {
            "key": "mobile_readability",
            "label": "排版节奏",
            "score": read_score,
            "note": read_note,
        },
        {"key": "voice_compliance", "label": "观点合规", "score": voice_score, "note": voice_note},
        {"key": "headline_craft", "label": "标题克制度", "score": head_score, "note": head_note},
    ]

    score_map = {dim["key"]: dim["score"] for dim in dimensions}
    overall_score = _clamp_score(
        sum(score_map[key] * weight for key, weight in _DIMENSION_WEIGHTS)
    )
    grade = _grade_for(overall_score)

    weakest = sorted(dimensions, key=lambda d: d["score"])
    strongest = max(dimensions, key=lambda d: d["score"])
    if weakest[0]["score"] >= 86:
        summary = (
            f"综合评分 {overall_score}（{grade}）：「{strongest['label']}」表现突出，"
            "整体可直接进入人工微调与发布检查。"
        )
    else:
        summary = (
            f"综合评分 {overall_score}（{grade}）：「{strongest['label']}」较稳，"
            f"建议优先修整「{weakest[0]['label']}」（{weakest[0]['score']} 分）。"
        )

    suggestion_map = {
        "anti_ai_cliche": (
            f"检查「{'、'.join(cliche_hits[:3])}」。保留必要的对比，其余直接写谁做了什么。"
            if cliche_hits
            else "排查模板提示符残留或禁用词替换痕，改写为更自然的一线口语。"
        ),
        "citation_grounding": (
            f"先清理或核对越界引用 {invalid_refs}，并核查无标注段落的事实出处。"
            if invalid_refs
            else "对照参考素材核实关键事实和数据，删除依据不足的论断。"
        ),
        "structure_fit": (
            "删除或改写模板提示符标签，确保正文有 2–3 个信息增量明确的 ## 二级小标题。"
            if leaks
            else "强化 ## 二级小节的递进关系，并在开篇/收尾呼应个人核心判断。"
        ),
        "mobile_readability": (
            f"将超过 140 字的长段落拆成 60–110 字短段（当前最长 {max_paragraph_chars} 字），"
            "并适当使用列表提炼步骤。"
            if max_paragraph_chars > 150
            else f"当前约 {char_count} 字，可按「{length_cfg['label']}」"
            f"（{word_min}–{word_max} 字）微调展开深度。"
        ),
        "voice_compliance": "收紧语气，把模棱两可的套话改为明确边界判断，并控制感叹号数量。",
        "headline_craft": (
            "彻底替换标题中残留的【】占位符，并补齐 3 条不同切口的备选标题。"
            if (title_placeholders or has_raw_brackets)
            else "精炼主标题至 12–32 字，三条备选标题各有侧重，避免夸大反差或收益。"
        ),
    }

    suggestions = [
        suggestion_map[dim["key"]]
        for dim in weakest
        if dim["score"] < 88
    ][:4]
    if not suggestions:
        suggestions = [
            "发布前再读一遍开头和结尾，删去换个选题也能照用的句子。"
        ]

    # Diagnostic labels and prose may themselves match a template's forbidden words.
    safe_cliches = [
        cleaned
        for item in cliche_hits
        if (cleaned := _sanitize_no_forbidden(item, forbidden_tokens))
    ]
    safe_dimensions = [
        {
            **dim,
            "label": _sanitize_no_forbidden(dim["label"], forbidden_tokens),
            "note": _sanitize_no_forbidden(dim["note"], forbidden_tokens),
        }
        for dim in dimensions
    ]
    safe_suggestions = [
        cleaned
        for item in suggestions
        if (cleaned := _sanitize_no_forbidden(item, forbidden_tokens))
    ]
    safe_summary = _sanitize_no_forbidden(summary, forbidden_tokens)

    return {
        "overall_score": overall_score,
        "grade": grade,
        "summary": safe_summary,
        "char_count": char_count,
        "paragraph_count": paragraph_count,
        "avg_paragraph_chars": avg_paragraph_chars,
        "max_paragraph_chars": max_paragraph_chars,
        "citation_coverage": citation_coverage,
        "cited_refs": cited_refs,
        "invalid_refs": invalid_refs,
        "cliche_hits": safe_cliches,
        "forbidden_hits_scrubbed": scrubbed_count,
        "dimensions": safe_dimensions,
        "suggestions": safe_suggestions,
    }
