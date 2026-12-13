"""Business logic for Module 3: Templates (模板库与爆款图文提炼流)."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.llm import get_llm_client
from app.core.models import Material, Template, TopicBriefing, TopicMaterialLink, utcnow
from app.core.responses import TemplateCategory, TemplateStatus
from app.core.seed import seed_deconstruct_preset_templates
from app.modules.templates.deconstructor import (
    analyze_pasted_markdown,
    classify_article_genre,
    fetch_article_for_deconstruct,
    get_deconstruct_playbook,
)
from app.modules.templates.schemas import (
    TemplateCreate,
    TemplateDeconstructRequest,
    TemplateExtractRequest,
    TemplateFetchUrlRequest,
    TemplateStatusUpdate,
    TemplateUpdate,
)

CATEGORY_DEFAULT_NAMES: dict[str, str] = {
    TemplateCategory.QUICK_COMMENT.value: "快讯速评·提炼骨架",
    TemplateCategory.DEEP_DIVE.value: "深度拆解·提炼骨架",
    TemplateCategory.TOOL_REVIEW.value: "工具实测·提炼骨架",
    TemplateCategory.OPINION_CLASH.value: "观点对垒·提炼骨架",
}

DEFAULT_IP_TONE_STYLE = (
    f"克制、实用、有清晰一线判断的「{settings.DEFAULT_IP_NAME}」口吻；"
    "先给核心结论再给事实依据，避免空泛情绪宣泄。"
)
DEFAULT_IP_FORBIDDEN_WORDS = [
    "颠覆一切",
    "震惊",
    "不转不是",
    "彻底杀死",
    "史诗级",
    "建议收藏",
]
DEFAULT_IP_CASE_PREFERENCES = (
    "优先引用近 48 小时内可追溯的真实发布、开源项目、实测耗时数据与明确来源链接，严禁虚构案例。"
)


def serialize_template(template: Template) -> dict[str, Any]:
    raw_hook = template.opening_hook if isinstance(template.opening_hook, dict) else {}
    opening_hook = {
        "hook_type": str(raw_hook.get("hook_type") or ""),
        "writing_instruction": str(raw_hook.get("writing_instruction") or ""),
        "suggested_words": int(raw_hook.get("suggested_words") or 120),
    }

    slots: list[dict[str, str]] = []
    for raw_slot in list(template.argument_slots or []):
        if isinstance(raw_slot, dict):
            slots.append(
                {
                    "slot_name": str(raw_slot.get("slot_name") or ""),
                    "progression_logic": str(raw_slot.get("progression_logic") or ""),
                    "writing_guidance": str(raw_slot.get("writing_guidance") or ""),
                }
            )

    return {
        "id": template.id,
        "name": template.name,
        "category": template.category,
        "target_ip": template.target_ip,
        "status": template.status,
        "title_formulas": list(template.title_formulas or []),
        "opening_hook": opening_hook,
        "argument_slots": slots,
        "case_citation_rules": template.case_citation_rules,
        "ending_action": template.ending_action,
        "tone_style": template.tone_style,
        "forbidden_words": list(template.forbidden_words or []),
        "case_preferences": template.case_preferences,
        "extraction_rationale": template.extraction_rationale,
        "source_article_id": template.source_article_id,
        "created_at": template.created_at.isoformat() if template.created_at else None,
        "updated_at": template.updated_at.isoformat() if template.updated_at else None,
    }


def list_templates(
    db: Session,
    category: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    stmt = select(Template)
    if category and category.strip() and category.strip().lower() != "all":
        cat_val = category.strip()
        if cat_val not in {c.value for c in TemplateCategory}:
            raise HTTPException(status_code=400, detail=f"无效的模板分类: {cat_val}")
        stmt = stmt.where(Template.category == cat_val)

    if status and status.strip() and status.strip().lower() != "all":
        status_val = status.strip()
        if status_val not in {s.value for s in TemplateStatus}:
            raise HTTPException(status_code=400, detail=f"无效的模板状态: {status_val}")
        stmt = stmt.where(Template.status == status_val)

    stmt = stmt.order_by(Template.id.asc())
    rows = db.scalars(stmt).all()
    return [serialize_template(row) for row in rows]


def get_template(db: Session, template_id: int) -> dict[str, Any]:
    template = db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{template_id} 不存在")
    return serialize_template(template)


def create_template(db: Session, payload: TemplateCreate) -> dict[str, Any]:
    now = utcnow()
    template = Template(
        name=payload.name,
        category=payload.category.value,
        target_ip=payload.target_ip,
        status=payload.status.value,
        title_formulas=payload.title_formulas,
        opening_hook=payload.opening_hook.model_dump(),
        argument_slots=[slot.model_dump() for slot in payload.argument_slots],
        case_citation_rules=payload.case_citation_rules,
        ending_action=payload.ending_action,
        tone_style=payload.tone_style or DEFAULT_IP_TONE_STYLE,
        forbidden_words=payload.forbidden_words,
        case_preferences=payload.case_preferences or DEFAULT_IP_CASE_PREFERENCES,
        extraction_rationale=payload.extraction_rationale,
        source_article_id=payload.source_article_id,
        created_at=now,
        updated_at=now,
    )
    db.add(template)
    db.commit()
    db.refresh(template)
    return serialize_template(template)


def update_template(db: Session, template_id: int, payload: TemplateUpdate) -> dict[str, Any]:
    template = db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{template_id} 不存在")

    updates = payload.model_dump(exclude_unset=True)
    for field, value in updates.items():
        if field in ("category", "status") and value is not None:
            setattr(template, field, value.value if hasattr(value, "value") else str(value))
        else:
            setattr(template, field, value)

    template.updated_at = utcnow()
    db.commit()
    db.refresh(template)
    return serialize_template(template)


def update_template_status(
    db: Session,
    template_id: int,
    payload: TemplateStatusUpdate,
) -> dict[str, Any]:
    template = db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{template_id} 不存在")
    template.status = payload.status.value
    template.updated_at = utcnow()
    db.commit()
    db.refresh(template)
    return serialize_template(template)


def delete_template(db: Session, template_id: int) -> dict[str, Any]:
    template = db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{template_id} 不存在")
    db.delete(template)
    db.commit()
    return {"deleted": True, "id": template_id}


def _parse_suggested_words(raw_val: Any, default: int = 120) -> int:
    if isinstance(raw_val, (int, float)) and not isinstance(raw_val, bool):
        parsed = int(raw_val)
    elif isinstance(raw_val, str):
        digits = "".join(ch for ch in raw_val if ch.isdigit())
        parsed = int(digits) if digits else default
    else:
        parsed = default
    return max(20, min(800, parsed))


def _normalize_template_skeleton_fields(
    extracted: dict[str, Any],
    category_value: str,
    *,
    default_rationale: str,
    source_article_id: int | None = None,
) -> dict[str, Any]:
    raw_hook = extracted.get("opening_hook")
    if not isinstance(raw_hook, dict):
        raw_hook = {}
    opening_hook = {
        "hook_type": str(raw_hook.get("hook_type") or "现象反差 + 核心结论前置"),
        "writing_instruction": str(
            raw_hook.get("writing_instruction")
            or "前 3 句点明行业现象与读者直觉的反差，快速抛出本文的核心判断，不铺陈过长背景。"
        ),
        "suggested_words": _parse_suggested_words(raw_hook.get("suggested_words"), 120),
    }

    raw_slots = extracted.get("argument_slots") or []
    argument_slots: list[dict[str, str]] = []
    for item in raw_slots:
        if isinstance(item, dict):
            argument_slots.append(
                {
                    "slot_name": str(item.get("slot_name") or "核心论点位"),
                    "progression_logic": str(item.get("progression_logic") or ""),
                    "writing_guidance": str(item.get("writing_guidance") or ""),
                }
            )

    suggested_name = str(
        extracted.get("suggested_name")
        or extracted.get("name")
        or CATEGORY_DEFAULT_NAMES.get(category_value, "AI 提炼新模板")
    ).strip()

    raw_formulas = [
        str(f).strip() for f in (extracted.get("title_formulas") or []) if str(f).strip()
    ]
    raw_forbidden = [
        str(w).strip() for w in (extracted.get("forbidden_words") or []) if str(w).strip()
    ]

    return {
        "suggested_name": suggested_name,
        "category": category_value,
        "title_formulas": raw_formulas,
        "opening_hook": opening_hook,
        "argument_slots": argument_slots,
        "case_citation_rules": str(
            extracted.get("case_citation_rules")
            or "每个核心论点位至少绑定 1 条原始素材事实或数据，正文以 [1][2] 标注来源，严禁脱离素材杜撰。"
        ),
        "ending_action": str(
            extracted.get("ending_action")
            or "用 2–3 条可执行清单收束全文，并在结尾抛出一个贴合读者工作场景的互动提问。"
        ),
        # 骨皮分离：默认绑定本 IP 的风格约束，交由人工校准
        "tone_style": str(extracted.get("tone_style") or DEFAULT_IP_TONE_STYLE),
        "forbidden_words": raw_forbidden or list(DEFAULT_IP_FORBIDDEN_WORDS),
        "case_preferences": str(
            extracted.get("case_preferences") or DEFAULT_IP_CASE_PREFERENCES
        ),
        "extraction_rationale": str(extracted.get("extraction_rationale") or default_rationale),
        "source_article_id": source_article_id,
    }


async def extract_template_skeleton(payload: TemplateExtractRequest) -> dict[str, Any]:
    """Call LLM to reverse-extract a de-contextualized skeleton + default IP constraints."""
    if not payload.sample_articles or len(payload.sample_articles) > 3:
        raise HTTPException(status_code=400, detail="请提供 1 至 3 篇非空标杆爆文正文")

    llm_client = get_llm_client()
    extracted = await llm_client.extract_template(
        category=payload.category.value,
        sample_articles=payload.sample_articles,
        highlight_note=payload.highlight_note,
    )

    return _normalize_template_skeleton_fields(
        extracted,
        payload.category.value,
        default_rationale=(
            f"基于输入的 {len(payload.sample_articles)} 篇标杆样本求同去内容化抽取出公共骨架，"
            "已剥离原案例中的具体产品与人物细节，请在校准步骤绑定本 IP 语气与禁用词。"
        ),
        source_article_id=payload.source_article_id,
    )


def _compact_article_telemetry(
    article_info: dict[str, Any], *, fallback_url: str = "", fallback_title: str = ""
) -> dict[str, Any]:
    return {
        "url": str(article_info.get("url") or fallback_url),
        "title": str(article_info.get("title") or fallback_title or "未命名样文"),
        "author": str(article_info.get("author") or ""),
        "publish_date": article_info.get("publish_date"),
        "word_count": int(article_info.get("word_count") or 0),
        "paragraph_count": int(article_info.get("paragraph_count") or 0),
        "heading_count": int(article_info.get("heading_count") or 0),
        "image_count": int(article_info.get("image_count") or 0),
        "code_block_count": int(article_info.get("code_block_count") or 0),
        "headings": [
            {"level": int(h.get("level") or 2), "text": str(h.get("text") or "")}
            for h in (article_info.get("headings") or [])[:16]
            if isinstance(h, dict) and str(h.get("text") or "").strip()
        ],
        "opening": str(article_info.get("opening") or ""),
        "ending": str(article_info.get("ending") or ""),
    }


async def fetch_article_url_for_template(payload: TemplateFetchUrlRequest) -> dict[str, Any]:
    """Fetch a public article URL (WeChat or web) and classify its structural telemetry."""
    fetched = await fetch_article_for_deconstruct(payload.url)
    if not fetched.get("success"):
        return {
            "success": False,
            "blocked": bool(fetched.get("blocked")),
            "needs_manual_paste": True,
            "url": str(fetched.get("url") or payload.url),
            "error": str(
                fetched.get("error") or "无法自动抓取该文章链接，请复制正文后粘贴拆解。"
            ),
            "article_info": None,
            "genre_guess": None,
        }

    genre_guess = classify_article_genre(fetched)
    return {
        "success": True,
        "blocked": False,
        "needs_manual_paste": False,
        "url": str(fetched.get("url") or payload.url),
        "error": None,
        "article_info": _compact_article_telemetry(fetched, fallback_url=payload.url),
        "genre_guess": genre_guess,
    }


async def deconstruct_article_to_template(payload: TemplateDeconstructRequest) -> dict[str, Any]:
    """Deconstruct a WeChat/web article URL or pasted text into a 4-genre reusable template."""
    if payload.manual_content:
        source_mode = "prefill_article" if payload.source_article_id else "manual_paste"
        article_info = analyze_pasted_markdown(
            payload.manual_content,
            title=payload.manual_title,
            url=payload.url,
        )
    else:
        source_mode = "url_fetch"
        article_info = await fetch_article_for_deconstruct(payload.url)
        if not article_info.get("success"):
            return {
                "needs_manual_paste": True,
                "blocked": bool(article_info.get("blocked")),
                "fetch_error": str(
                    article_info.get("error")
                    or "该链接无法自动抓全正文，请复制文章全文后粘贴到下方继续拆解。"
                ),
                "source_mode": source_mode,
                "article_info": _compact_article_telemetry(
                    {}, fallback_url=payload.url, fallback_title=payload.manual_title
                ),
            }

    genre_guess = classify_article_genre(article_info)
    resolved_cat = (
        payload.category_override.value
        if payload.category_override is not None
        else str(genre_guess.get("category") or TemplateCategory.DEEP_DIVE.value)
    )
    playbook = get_deconstruct_playbook(resolved_cat)
    llm_client = get_llm_client()
    extracted = await llm_client.deconstruct_article(
        article_info=article_info,
        genre_guess=genre_guess,
        playbook=playbook,
        category_override=payload.category_override.value if payload.category_override else None,
        highlight_note=payload.highlight_note,
    )

    final_cat = str(extracted.get("category") or resolved_cat)
    if final_cat not in CATEGORY_DEFAULT_NAMES:
        final_cat = resolved_cat
    final_playbook = get_deconstruct_playbook(final_cat)

    skeleton = _normalize_template_skeleton_fields(
        extracted,
        final_cat,
        default_rationale=(
            f"已基于输入文章的章节结构和段落节奏完成去内容化拆解，判定体裁为「{final_cat}」。"
        ),
        source_article_id=payload.source_article_id,
    )

    raw_map = extracted.get("structure_map") or []
    structure_map: list[dict[str, str]] = []
    for entry in raw_map:
        if isinstance(entry, dict):
            orig = str(entry.get("original_section") or "").strip()
            role = str(entry.get("abstract_role") or "").strip()
            if orig or role:
                structure_map.append(
                    {
                        "original_section": orig or "正文章节",
                        "abstract_role": role or "核心论证模块",
                    }
                )

    raw_pacing = extracted.get("pacing_notes")
    if not isinstance(raw_pacing, dict):
        raw_pacing = {}
    pacing_defaults = dict(final_playbook.get("pacing_guide") or {})
    pacing_notes = {
        "opening_strategy": str(
            raw_pacing.get("opening_strategy")
            or pacing_defaults.get("opening_strategy")
            or "结论或反差事实先行，快速建立阅读钩子"
        ),
        "paragraph_rhythm": str(
            raw_pacing.get("paragraph_rhythm")
            or pacing_defaults.get("paragraph_rhythm")
            or "短段推进，单段尽量不超过 3-4 行"
        ),
        "heading_style": str(
            raw_pacing.get("heading_style")
            or pacing_defaults.get("heading_style")
            or "用可扫读的结论型小标题切分节奏"
        ),
        "ending_strategy": str(
            raw_pacing.get("ending_strategy")
            or pacing_defaults.get("ending_strategy")
            or skeleton["ending_action"]
        ),
    }

    reasons = [
        str(item).strip()
        for item in (extracted.get("category_reasons") or genre_guess.get("reasons") or [])
        if str(item).strip()
    ]

    return {
        "needs_manual_paste": False,
        "blocked": False,
        "fetch_error": None,
        "source_mode": source_mode,
        "article_info": _compact_article_telemetry(
            article_info, fallback_url=payload.url, fallback_title=payload.manual_title
        ),
        "genre_confidence": float(genre_guess.get("confidence") or 0.72),
        "category_reasons": reasons[:3],
        "structure_map": structure_map,
        "pacing_notes": pacing_notes,
        **skeleton,
    }


def seed_preset_templates(db: Session) -> dict[str, Any]:
    """Idempotently import the 4 built-in article-deconstruct genre preset templates."""
    result = seed_deconstruct_preset_templates(db, respect_migration_flag=False)
    return {
        "inserted_count": int(result["inserted_count"]),
        "skipped_count": int(result["skipped_count"]),
        "inserted": [serialize_template(t) for t in result["inserted"]],
        "templates": list_templates(db),
    }


async def run_trial_preview(
    db: Session,
    template_id: int,
    topic_id: int,
) -> dict[str, Any]:
    template = db.get(Template, template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{template_id} 不存在")

    topic = db.get(TopicBriefing, topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail=f"话题简报 #{topic_id} 不存在")

    links = db.scalars(
        select(TopicMaterialLink)
        .where(TopicMaterialLink.topic_id == topic.id)
        .order_by(TopicMaterialLink.id.asc())
    ).all()
    material_ids = [link.material_id for link in links]
    materials: list[Material] = []
    if material_ids:
        fetched = db.scalars(select(Material).where(Material.id.in_(material_ids))).all()
        by_id = {m.id: m for m in fetched}
        materials = [by_id[mid] for mid in material_ids if mid in by_id]

    template_dict = serialize_template(template)
    topic_dict = {
        "id": topic.id,
        "title": topic.title,
        "one_line_summary": topic.one_line_summary,
        "why_worth_writing": topic.why_worth_writing,
    }
    material_dicts = [
        {
            "id": m.id,
            "title": m.title,
            "url": m.url,
            "source_name": m.source_name,
            "summary": m.summary,
            "content": m.content[:800],
        }
        for m in materials
    ]

    llm_client = get_llm_client()
    result = await llm_client.trial_preview(
        template=template_dict,
        topic=topic_dict,
        materials=material_dicts,
    )

    return {
        "preview_title": str(result.get("preview_title") or topic.title),
        "preview_outline": list(result.get("preview_outline") or []),
        "preview_opening": str(result.get("preview_opening") or ""),
        "alignment_note": str(
            result.get("alignment_note")
            or f"已按「{template.name}」骨架与 {len(materials)} 条关联素材生成试写验证预览。"
        ),
    }
