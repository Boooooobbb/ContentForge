"""Business logic for Module 4: Studio (成稿工作台 · 初稿生成、微循环调优与公众号导出)."""

from __future__ import annotations

import asyncio
import html as html_lib
import inspect
import re
import uuid
from collections.abc import Callable
from datetime import datetime
from typing import Any

from fastapi import HTTPException
from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core import writing_memory
from app.core.draft_quality import evaluate_draft_quality, without_sources
from app.core.image_gen import (
    SUPPORTED_IMAGE_RATIOS,
    SUPPORTED_IMAGE_STYLES,
    SUPPORTED_IMAGE_USAGES,
    get_image_config_status,
    get_image_generator_client,
    is_safe_image_url,
)
from app.core.llm import (
    DRAFT_VARIANT_ANGLES,
    OpenAICompatibleLLMClient,
    get_llm_client,
)
from app.core.models import (
    Article,
    Material,
    RuntimeKV,
    Template,
    TopicBriefing,
    TopicMaterialLink,
    pool_start,
    utcnow,
)
from app.core.prompts import PROMPT_PRESETS_META
from app.core.responses import ArticleStatus, TemplateStatus, TopicStatus
from app.modules.sources import stories
from app.modules.sources.service import serialize_material, serialize_material_row
from app.modules.studio import article_assets, cover_icons
from app.modules.studio.report_images import (
    ReportImage,
    insert_images,
    layout_selected_images,
    selected_images,
    vision_parts,
)
from app.modules.studio.schemas import (
    ArchiveImageRequest,
    StudioAnnotationApplyAllRequest,
    StudioAnnotationApplyRequest,
    StudioAnnotationCreateRequest,
    StudioArticleSaveRequest,
    StudioGenerateRequest,
    StudioImageGenerateRequest,
    StudioRegenerateRequest,
    StudioSelectVariantRequest,
)

MAX_IMAGES_PER_ARTICLE = 12
_VARIANT_EDIT_FIELDS = ("title", "title_options", "outline", "content_markdown")
_ANNOTATION_CONTEXT_CHARS = 500
_ANNOTATION_SPAN_NOT_FOUND = "未能在当前正文中定位到标注片段，请重新选中文本后添加标注"
_BUILTIN_DRAFT_METHODS = (OpenAICompatibleLLMClient.generate_draft,)
_BUILTIN_VARIANT_METHODS = (
    OpenAICompatibleLLMClient.generate_draft_variants,
)


def _variants_key(article_id: int) -> str:
    return f"studio_variants:{article_id}"


def _annotations_key(article_id: int) -> str:
    return f"studio_annotations:{article_id}"


def _read_studio_state(db: Session, key: str) -> dict[str, Any]:
    row = db.get(RuntimeKV, key, populate_existing=True)
    return row.value if row is not None and isinstance(row.value, dict) else {}


def _state_items(state: dict[str, Any]) -> list[dict[str, Any]]:
    items = state.get("items")
    return [dict(item) for item in items if isinstance(item, dict)] if isinstance(items, list) else []


def _write_studio_state(db: Session, key: str, value: dict[str, Any]) -> None:
    row = db.get(RuntimeKV, key)
    now = utcnow()
    if row is None:
        try:
            with db.begin_nested():
                db.add(RuntimeKV(key=key, value=value, updated_at=now))
            return
        except IntegrityError:
            row = db.get(RuntimeKV, key, populate_existing=True)
            if row is None:
                raise
    row.value = value
    row.updated_at = now


def _get_article(db: Session, article_id: int) -> Article:
    article = db.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")
    return article


def _lock_article(
    db: Session, article_id: int, expected_updated_at: datetime | None = None
) -> Article:
    # Serialize related writes on PostgreSQL and SQLite without holding a lock during LLM I/O.
    db.execute(
        update(Article)
        .where(Article.id == article_id)
        .values(updated_at=Article.updated_at)
        .execution_options(synchronize_session=False)
    )
    article = db.get(Article, article_id, populate_existing=True)
    if article is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")
    if expected_updated_at is not None and article.updated_at != expected_updated_at:
        raise HTTPException(status_code=409, detail="稿件已更新，请刷新后重试")
    return article


def _find_variant(
    variants: list[dict[str, Any]], variant_id: str | None
) -> dict[str, Any] | None:
    if variant_id is None:
        return None
    return next((variant for variant in variants if variant.get("id") == variant_id), None)


def _copy_variant_to_article(article: Article, variant: dict[str, Any]) -> None:
    for field in (*_VARIANT_EDIT_FIELDS, "citations"):
        setattr(article, field, variant[field])


def _save_generated_variants(
    db: Session,
    article: Article,
    selected_variant_id: str | None,
    variants: list[dict[str, Any]],
    writing_controls: dict[str, str],
    expected_count: int,
    previous_images: set[str] | None = None,
) -> set[str]:
    """Commit cleanup with the last requested variant, under the article lock."""
    state: dict[str, Any] = {
        "selected_variant_id": selected_variant_id,
        "items": variants,
        "writing_controls": writing_controls,
    }
    removed = set()
    if previous_images:
        if len(variants) == expected_count:
            removed = article_assets.release(
                db, article.id, previous_images, article.content_markdown, variants, allow_undo=False,
            )
        else:
            # A failed or interrupted stream can be retried on a different server.
            state["pending_images"] = sorted(previous_images)
    _write_studio_state(db, _variants_key(article.id), state)
    return removed


def _writing_controls(state: dict[str, Any]) -> dict[str, str]:
    stored_controls = state.get("writing_controls")
    controls = stored_controls if isinstance(stored_controls, dict) else {}
    return {
        "length_preset": controls.get("length_preset") or "standard",
        "style_preset": controls.get("style_preset") or "balanced",
    }


def _quality_report(
    draft: dict[str, Any],
    template: dict[str, Any] | None,
    personal_viewpoint: str | None,
    length_preset: str,
    previous_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    stored_report = previous_report if isinstance(previous_report, dict) else {}
    return evaluate_draft_quality(
        title=draft["title"],
        title_options=draft["title_options"],
        outline=draft["outline"],
        content_markdown=draft["content_markdown"],
        citations=draft["citations"],
        template=template,
        personal_viewpoint=personal_viewpoint or "",
        length_preset=length_preset,
        generation_audit=stored_report,
        forbidden_hits_scrubbed=stored_report.get("forbidden_hits_scrubbed", 0),
    )


def _quality_template(template: Template | None) -> dict[str, Any] | None:
    if template is None:
        return None
    return {"forbidden_words": template.forbidden_words, "argument_slots": template.argument_slots}


def _refresh_variant_quality(
    db: Session, article: Article, variant: dict[str, Any], length_preset: str
) -> None:
    template = db.get(Template, article.template_id) if article.template_id is not None else None
    variant["quality_report"] = _quality_report(
        variant,
        _quality_template(template),
        article.personal_viewpoint,
        length_preset,
        variant.get("quality_report"),
    )


def _serialize_template(template: Template) -> dict[str, Any]:
    raw_hook = template.opening_hook if isinstance(template.opening_hook, dict) else {}
    return {
        "id": template.id,
        "name": template.name,
        "category": template.category,
        "target_ip": template.target_ip,
        "status": template.status,
        "title_formulas": list(template.title_formulas or []),
        "opening_hook": {
            "hook_type": str(raw_hook.get("hook_type") or ""),
            "writing_instruction": str(raw_hook.get("writing_instruction") or ""),
            "suggested_words": int(raw_hook.get("suggested_words") or 120),
        },
        "argument_slots": list(template.argument_slots or []),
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


def _get_topic_linked_materials(db: Session, topic_id: int) -> list[Material]:
    links = db.scalars(
        select(TopicMaterialLink)
        .where(TopicMaterialLink.topic_id == topic_id)
        .order_by(TopicMaterialLink.id.asc())
    ).all()
    mat_ids = list(dict.fromkeys(link.material_id for link in links))
    if not mat_ids:
        return []
    rows = db.scalars(select(Material).where(Material.id.in_(mat_ids))).all()
    by_id = {m.id: m for m in rows}
    return [by_id[mid] for mid in mat_ids if mid in by_id]


def _serialize_topic(
    db: Session,
    topic: TopicBriefing,
    linked_materials: list[Material],
    *,
    template_map: dict[int, Template] | None = None,
) -> dict[str, Any]:
    rec_tpl_name: str | None = None
    if topic.recommended_template_id is not None:
        rec_tpl = (
            template_map.get(topic.recommended_template_id)
            if template_map is not None
            else None
        )
        if rec_tpl is None:
            rec_tpl = db.get(Template, topic.recommended_template_id)
        rec_tpl_name = rec_tpl.name if rec_tpl else None

    return {
        "id": topic.id,
        "title": topic.title,
        "one_line_summary": topic.one_line_summary,
        "why_worth_writing": topic.why_worth_writing,
        "source_count": max(topic.source_count, len(linked_materials)),
        "heat_score": topic.heat_score,
        "timeliness_score": topic.timeliness_score,
        "relevance_score": topic.relevance_score,
        "recommended_template_id": topic.recommended_template_id,
        "recommended_template_name": rec_tpl_name,
        "status": topic.status,
        "is_manual": topic.is_manual,
        "merged_from_ids": list(topic.merged_from_ids or []),
        "briefing_date": topic.briefing_date,
        "materials": [serialize_material(m) for m in linked_materials],
        "created_at": topic.created_at.isoformat() if topic.created_at else None,
        "updated_at": topic.updated_at.isoformat() if topic.updated_at else None,
    }


def _serialize_article(
    db: Session,
    article: Article,
    *,
    preloaded_topic: TopicBriefing | None = None,
    template_map: dict[int, Template] | None = None,
) -> dict[str, Any]:
    state = _read_studio_state(db, _variants_key(article.id))
    variants = _state_items(state)
    selected_id = state.get("selected_variant_id")
    selected = _find_variant(variants, selected_id) or {}
    topic_title: str | None = None
    if article.topic_id is not None:
        if preloaded_topic is not None and preloaded_topic.id == article.topic_id:
            topic_title = preloaded_topic.title
        else:
            topic = db.get(TopicBriefing, article.topic_id)
            topic_title = topic.title if topic else None

    template: Template | None = None
    if article.template_id is not None:
        if template_map is not None:
            template = template_map.get(article.template_id)
        if template is None:
            template = db.get(Template, article.template_id)
    draft = {
        "title": article.title,
        "title_options": list(article.title_options or []),
        "outline": list(article.outline or []),
        "content_markdown": article.content_markdown,
        "citations": list(article.citations or []),
    }
    return {
        "id": article.id,
        "topic_id": article.topic_id,
        "template_id": article.template_id,
        "topic_title": topic_title,
        "template_name": template.name if template else None,
        "template_category": template.category if template else None,
        **draft,
        "draft_variants": variants,
        "selected_variant_id": selected_id,
        "quality_report": _quality_report(
            draft,
            _quality_template(template),
            article.personal_viewpoint,
            _writing_controls(state)["length_preset"],
            selected.get("quality_report"),
        ),
        "editorial_plan": selected.get("editorial_plan"),
        "annotations": _state_items(_read_studio_state(db, _annotations_key(article.id))),
        "personal_viewpoint": article.personal_viewpoint,
        "status": article.status,
        "publish_url": article.publish_url,
        "self_rating": article.self_rating,
        "review_note": article.review_note,
        "generation_count": article.generation_count,
        "created_at": article.created_at.isoformat() if article.created_at else None,
        "updated_at": article.updated_at.isoformat() if article.updated_at else None,
    }


def _fetch_materials_ordered(db: Session, material_ids: list[int]) -> list[Material]:
    unique_ids = list(dict.fromkeys(material_ids))
    if not unique_ids:
        return []
    rows = db.scalars(select(Material).where(Material.id.in_(unique_ids))).all()
    by_id = {m.id: m for m in rows}
    return [by_id[mid] for mid in unique_ids if mid in by_id]


def list_report_images(db: Session, article_id: int, base: str) -> list[dict[str, str]]:
    """Return cached originals for the current draft, even after its event leaves the feed."""
    article = _get_article(db, article_id)
    ids = [
        c["material_id"] for c in article.citations or []
        if isinstance(c, dict) and isinstance(c.get("material_id"), int)
    ]
    materials = _fetch_materials_ordered(db, ids)
    sources = {m.id: m.source_name for m in materials}
    images: dict[str, dict[str, str]] = {}
    saved = article_assets.stored_keys(db, article_id)
    for image in selected_images(db, materials, []):
        info = images.setdefault(image.url, {
            "url": image.url, "alt": image.alt,
            "title": image.title, "source": sources[image.material_id],
        })
        if image.thumbnail:
            info["thumbnail"] = image.thumbnail
        if article_assets.key(image.url) in saved:
            info["archived_url"] = article_assets.address(base, article_id, image.url)
    return list(images.values())


def _image_sources(db: Session, article_id: int, base: str) -> dict[str, str]:
    sources = {i["url"]: i.get("thumbnail", "") for i in list_report_images(db, article_id, base)}
    for image in _load_article_images(db, article_id):
        url = image.get("image_url", "")
        if url.startswith("https://") and "/api/v1/studio/articles/" not in url:
            sources[url] = ""
    return sources


async def archive_image(
    db: Session, article_id: int, payload: ArchiveImageRequest, base: str,
) -> str:
    """Only allow a verified report original or an existing gallery image."""
    sources = _image_sources(db, article_id, base)
    url = payload.url
    if url not in sources and payload.report_key:
        report = await stories.brief(payload.report_key)
        sources.update({i["url"]: i.get("thumbnail", "") for i in report["images"]})
    if url not in sources:
        raise HTTPException(409, "报道图片已变化，请重新选择。")
    batch = article_assets.ImageBatch(base, sources, article_assets.stored_keys(db, article_id))
    await batch.prepare([f"![]({url})"])
    _lock_article(db, article_id)
    saved = batch.persist(db, article_id).get(url)
    if not saved:
        raise HTTPException(502, "图片暂时无法保存，请重试或选择其他图片。")
    article_assets.hold_asset(db, article_id, url)
    db.commit()
    return saved


async def archive_existing_images(
    db: Session, article_id: int, expected_updated_at: datetime, base: str,
) -> dict[str, Any]:
    """Repair existing drafts in place. Never replay old text over concurrent edits."""
    article = _get_article(db, article_id)
    if article.updated_at != expected_updated_at:
        raise HTTPException(409, "稿件已更新，请刷新后重试")
    variants = _state_items(_read_studio_state(db, _variants_key(article_id)))
    sources = _image_sources(db, article_id, base)
    batch = article_assets.ImageBatch(base, sources, article_assets.stored_keys(db, article_id))
    await batch.prepare([article.content_markdown, *(v["content_markdown"] for v in variants)])
    article = _lock_article(db, article_id, expected_updated_at)
    state = _read_studio_state(db, _variants_key(article_id))
    variants = _state_items(state)
    failed = sum(item is None for item in batch.files.values())
    links = batch.persist(db, article_id)
    changed = 0
    annotations = list_article_annotations(db, article_id)

    def rewrite(body: str, variant_id: str | None) -> str:
        nonlocal changed
        updated = article_assets.replace(body, links)
        if updated != body:
            changed += 1
            for note in annotations:
                if note.get("variant_id") == variant_id:
                    for field in ("start_offset", "end_offset"):
                        note[field] = len(article_assets.replace(body[:note[field]], links))
        return updated

    article.content_markdown = rewrite(article.content_markdown, None)
    for variant in variants:
        variant["content_markdown"] = rewrite(variant["content_markdown"], variant["id"])
    if changed:
        article.updated_at = utcnow()
        _write_studio_state(db, _variants_key(article_id), {**state, "items": variants})
        if annotations:
            _write_studio_state(db, _annotations_key(article_id), {"items": annotations})
    db.commit()
    return {"article_id": article_id, "changed_bodies": changed, "failed": failed}


def _material_to_llm_dict(material: Material) -> dict[str, Any]:
    return {
        "id": material.id,
        "title": material.title,
        "url": material.url,
        "source_name": material.source_name,
        "summary": material.summary,
        "content": material.content,
        "tags": list(material.tags or []),
    }


def _normalize_citations(
    raw_citations: Any,
    materials: list[Material],
) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    if isinstance(raw_citations, list):
        for idx, item in enumerate(raw_citations, start=1):
            if not isinstance(item, dict):
                continue
            normalized.append(
                {
                    "ref_index": int(item.get("ref_index") or idx),
                    "material_id": item.get("material_id"),
                    "title": str(item.get("title", f"参考素材 {idx}") or ""),
                    "url": str(item.get("url") or ""),
                    "source_name": str(item.get("source_name", "原始素材") or ""),
                    "snippet": str(item.get("snippet") or ""),
                }
            )
    if normalized:
        return normalized

    return [
        {
            "ref_index": idx,
            "material_id": mat.id,
            "title": mat.title,
            "url": mat.url,
            "source_name": mat.source_name,
            "snippet": mat.summary or mat.content[:140],
        }
        for idx, mat in enumerate(materials, start=1)
    ]


DraftEmitter = Callable[[dict[str, Any]], None]


async def _generate_variants(
    *,
    db: Session,
    save_first: Callable[[list[dict[str, Any]], article_assets.ImageBatch], dict[str, Any]],
    asset_origin: str,
    article_id: int | None = None,
    emit: DraftEmitter | None,
    topic: dict[str, Any],
    materials: list[Material],
    images: list[ReportImage],
    automatic_images: bool,
    template: dict[str, Any],
    personal_viewpoint: str,
    instruction: str | None = None,
    variant_count: int,
    fallback_title: str,
    length_preset: str,
    style_preset: str,
) -> dict[str, Any]:
    client = get_llm_client()
    if any("AIHOT 报道" in (m.tags or []) for m in materials):
        topic = {**topic, "one_line_summary": "", "why_worth_writing": ""}
    generate_variants = getattr(client, "generate_draft_variants", None)
    args: dict[str, Any] = {
        "topic": topic,
        "materials": [_material_to_llm_dict(material) for material in materials],
        "template": template,
        "personal_viewpoint": personal_viewpoint,
    }
    if instruction is not None:
        args["instruction"] = instruction
    # A single-draft integration may override the old method or supply only that method.
    legacy_override = (
        getattr(generate_variants, "__func__", None) in _BUILTIN_VARIANT_METHODS
        and getattr(client.generate_draft, "__func__", None) not in _BUILTIN_DRAFT_METHODS
    )
    single_draft = not callable(generate_variants) or (variant_count == 1 and legacy_override)
    generate = client.generate_draft if single_draft else generate_variants
    parameters = inspect.signature(generate).parameters
    accepts_kwargs = any(
        param.kind == inspect.Parameter.VAR_KEYWORD for param in parameters.values()
    )
    if images and not automatic_images and ("image_parts" in parameters or accepts_kwargs):
        args["image_parts"] = await vision_parts(images, materials)
    for name, value in {"length_preset": length_preset, "style_preset": style_preset}.items():
        param = parameters.get(name)
        if accepts_kwargs or (
            param is not None
            and param.kind in (
                inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY
            )
        ):
            args[name] = value

    def prepare(draft: dict[str, Any]) -> dict[str, Any]:
        title_options = [
            str(option).strip()
            for option in (draft.get("title_options") or [])
            if str(option).strip()
        ]
        title = str(draft.get("title") or (title_options[0] if title_options else fallback_title)).strip()
        editorial_plan = draft.get("editorial_plan")
        variant = {
            "id": draft["id"],
            "label": draft["label"],
            "angle_summary": draft["angle_summary"],
            "title": title,
            "title_options": title_options or [title],
            "outline": [str(item).strip() for item in (draft.get("outline") or []) if str(item).strip()],
            "content_markdown": str(draft.get("content_markdown") or "").strip(),
            "citations": _normalize_citations(draft.get("citations"), materials),
            "editorial_plan": editorial_plan if isinstance(editorial_plan, dict) else None,
        }
        report = draft.get("quality_report")
        audit = (
            report if isinstance(report, dict) else _quality_report(
                variant, template, personal_viewpoint, length_preset
            )
        )
        if images and not automatic_images:
            variant["content_markdown"], variant["fallback_image_count"] = layout_selected_images(
                variant["content_markdown"], variant["citations"], images
            )
        else:
            variant["content_markdown"] = insert_images(
                variant["content_markdown"], variant["citations"], images, automatic=True
            )
        variant["title"] = without_sources(variant["title"])
        for field in ("title_options", "outline"):
            variant[field] = [without_sources(item) for item in variant[field]]
        variant["quality_report"] = _quality_report(
            variant, template, personal_viewpoint, length_preset, audit
        )
        return variant

    first: dict[str, Any] | None = None
    batch = article_assets.ImageBatch(
        asset_origin, {img.url: img.thumbnail for img in images},
        article_assets.stored_keys(db, article_id) if article_id and images else None,
    )
    # All hand-picked images will be used. Fetch alongside writing, once for all angles.
    prefetch = asyncio.create_task(batch.prepare([f"![]({url})" for url in batch.sources])) if (
        images and not automatic_images
    ) else None
    saving = asyncio.Lock()

    async def publish(draft: dict[str, Any]) -> None:
        async with saving:
            variant = prepare(draft)
            if prefetch:
                await prefetch
            if first and images:
                # The user may already have removed an image from the first draft.
                batch.existing = article_assets.stored_keys(db, first["id"])
                db.rollback()
            if not prefetch or first:
                await batch.prepare([variant["content_markdown"]])
            persist_variant(variant)

    def persist_variant(variant: dict[str, Any]) -> None:
        nonlocal first
        assert emit is not None
        if first is None:
            first = save_first([variant], batch)
            db.rollback()  # Release the read transaction opened by serialization.
            emit({"article": first})
            return

        # A save or variant switch may have committed since the first result.
        # Lock and merge into the latest state without touching the editor's revision.
        article = _lock_article(db, first["id"])
        if article.generation_count != first["generation_count"]:
            raise HTTPException(409, "稿件已重新生成，已停止添加旧方案。")
        state = _read_studio_state(db, _variants_key(article.id))
        items = _state_items(state)
        if _find_variant(items, variant["id"]):
            db.rollback()
            return
        _store_variant_images(db, article.id, [variant], batch)
        items.append(variant)
        items.sort(key=lambda item: item["id"])
        removed = _save_generated_variants(
            db, article, state["selected_variant_id"], items, _writing_controls(state),
            variant_count, set(state.get("pending_images", [])),
        )
        writing_memory.remember_variant(db, article, variant)
        db.commit()
        event: dict[str, Any] = {"variant": variant}
        if removed:
            event["released_images"] = sorted(removed)
        emit(event)

    try:
        if single_draft:
            draft = await generate(**args)
            label, angle_summary = DRAFT_VARIANT_ANGLES[0]
            drafts = [{**draft, "id": "var_1", "label": label, "angle_summary": angle_summary}]
        else:
            if emit and "on_variant" in parameters:
                args["on_variant"] = publish
            drafts = await generate(**args, variant_count=variant_count)
        if prefetch:
            await prefetch
    finally:
        if prefetch and not prefetch.done():
            prefetch.cancel()
            await asyncio.gather(prefetch, return_exceptions=True)
    if first is not None:
        return first
    if not drafts:
        raise HTTPException(status_code=502, detail="模型未返回可用的稿件方案")
    variants = [prepare(draft) for draft in drafts]
    if not prefetch:
        await batch.prepare([v["content_markdown"] for v in variants])
    result = save_first(variants, batch)
    if emit:
        emit({"article": result})
    return result


def _store_variant_images(
    db: Session, article_id: int, variants: list[dict], batch: article_assets.ImageBatch
) -> None:
    links = batch.persist(db, article_id)
    for variant in variants:
        variant["content_markdown"] = article_assets.replace(variant["content_markdown"], links)


def get_prompt_presets() -> dict[str, Any]:
    return PROMPT_PRESETS_META


def get_studio_context(
    db: Session,
    topic_id: int | None = None,
    article_id: int | None = None,
    *,
    include_recent_content: bool = True,
) -> dict[str, Any]:
    active_templates = list(
        db.scalars(
            select(Template)
            .where(Template.status == TemplateStatus.ACTIVE.value)
            .order_by(Template.id.asc())
        ).all()
    )
    active_templates_by_id = {tpl.id: tpl for tpl in active_templates}
    active_template_ids = set(active_templates_by_id)

    article: Article | None = None
    if article_id is not None:
        article = db.get(Article, article_id)
        if article is None:
            raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")

    topic: TopicBriefing | None = None
    if topic_id is not None:
        topic = db.get(TopicBriefing, topic_id)
        if topic is None:
            raise HTTPException(status_code=404, detail=f"话题简报 #{topic_id} 不存在")
    elif article is not None and article.topic_id is not None:
        topic = db.get(TopicBriefing, article.topic_id)
    else:
        topic = db.scalar(
            select(TopicBriefing)
            .where(TopicBriefing.status != TopicStatus.IGNORED.value)
            .order_by(TopicBriefing.updated_at.desc(), TopicBriefing.id.desc())
            .limit(1)
        )

    linked_materials: list[Material] = (
        _get_topic_linked_materials(db, topic.id) if topic is not None else []
    )

    cited_ids: list[int] = []
    if article is not None and isinstance(article.citations, list):
        for cite in article.citations:
            if isinstance(cite, dict) and isinstance(cite.get("material_id"), int):
                cited_ids.append(cite["material_id"])
    cited_materials = _fetch_materials_ordered(db, cited_ids)

    serialized_materials: list[dict[str, Any]] = []
    seen_mat_ids: set[int] = set()
    for mat in [*linked_materials, *cited_materials]:
        if mat.id not in seen_mat_ids:
            seen_mat_ids.add(mat.id)
            serialized_materials.append(serialize_material(mat, include_content=True))

    if include_recent_content:
        recent_materials = list(
            db.scalars(
                select(Material)
                .where(Material.fetched_at >= pool_start())
                .order_by(Material.fetched_at.desc(), Material.id.desc())
                .limit(20)
            ).all()
        )
        for mat in recent_materials:
            if mat.id not in seen_mat_ids:
                seen_mat_ids.add(mat.id)
                serialized_materials.append(serialize_material(mat, include_content=True))
    else:
        recent_rows = list(
            db.execute(
                select(
                    Material.id,
                    Material.source_id,
                    Material.title,
                    Material.url,
                    Material.summary,
                    Material.source_name,
                    Material.tags,
                    Material.published_at,
                    Material.fetched_at,
                    Material.is_manual,
                    func.length(Material.content).label("content_length"),
                )
                .where(Material.fetched_at >= pool_start())
                .order_by(Material.fetched_at.desc(), Material.id.desc())
                .limit(20)
            ).all()
        )
        for row in recent_rows:
            rid = int(row.id)
            if rid not in seen_mat_ids:
                seen_mat_ids.add(rid)
                serialized_materials.append(serialize_material_row(row))

    if cited_materials:
        selected_material_ids = [m.id for m in cited_materials]
    elif linked_materials:
        selected_material_ids = [m.id for m in linked_materials]
    else:
        selected_material_ids = [int(m["id"]) for m in serialized_materials[:3]]

    recommended_template_id: int | None = None
    if article is not None and article.template_id in active_template_ids:
        recommended_template_id = article.template_id
    elif topic is not None and topic.recommended_template_id in active_template_ids:
        recommended_template_id = topic.recommended_template_id
    elif active_templates:
        recommended_template_id = active_templates[0].id

    return {
        "topic": (
            _serialize_topic(
                db, topic, linked_materials, template_map=active_templates_by_id
            )
            if topic is not None
            else None
        ),
        "available_materials": serialized_materials,
        "selected_material_ids": selected_material_ids,
        "active_templates": [_serialize_template(t) for t in active_templates],
        "recommended_template_id": recommended_template_id,
        "article": (
            _serialize_article(
                db,
                article,
                preloaded_topic=topic,
                template_map=active_templates_by_id,
            )
            if article is not None
            else None
        ),
        "image_config": get_image_config_status(),
        "images": _load_article_images(db, article.id) if article is not None else [],
    }


async def generate_article_draft(
    db: Session,
    payload: StudioGenerateRequest,
    emit: DraftEmitter | None = None,
    *, asset_origin: str,
) -> dict[str, Any]:
    topic = db.get(TopicBriefing, payload.topic_id)
    if topic is None:
        raise HTTPException(status_code=404, detail=f"话题简报 #{payload.topic_id} 不存在")

    template = db.get(Template, payload.template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{payload.template_id} 不存在")
    if template.status != TemplateStatus.ACTIVE.value:
        raise HTTPException(
            status_code=400,
            detail="成稿工作台仅允许使用「启用」状态的模板，请先在模板库完成验证并启用该模板",
        )

    if payload.material_ids:
        materials = _fetch_materials_ordered(db, payload.material_ids)
        if len(materials) != len(set(payload.material_ids)):
            raise HTTPException(409, "部分所选素材已失效，请刷新后重新选择信源。")
    else:
        materials = _get_topic_linked_materials(db, topic.id)

    if not materials:
        raise HTTPException(
            status_code=400,
            detail="请至少勾选 1 条原始素材，遵循「模板负责结构，素材负责事实，严禁纯编」硬约束",
        )

    topic_dict = {
        "id": topic.id,
        "title": topic.title,
        "one_line_summary": topic.one_line_summary,
        "why_worth_writing": topic.why_worth_writing,
    }
    writing_controls = {"length_preset": payload.length_preset, "style_preset": payload.style_preset}

    def save_first(variants: list[dict[str, Any]], batch: article_assets.ImageBatch) -> dict[str, Any]:
        selected = variants[0]

        now = utcnow()
        article = Article(
            topic_id=topic.id,
            template_id=template.id,
            personal_viewpoint=payload.personal_viewpoint,
            status=ArticleStatus.DRAFT.value,
            publish_url="",
            self_rating=None,
            review_note="",
            generation_count=1,
            created_at=now,
            updated_at=now,
        )
        _copy_variant_to_article(article, selected)
        db.add(article)

        topic.status = TopicStatus.DRAFTED.value
        topic.updated_at = now

        db.flush()
        _store_variant_images(db, article.id, variants, batch)
        article.content_markdown = selected["content_markdown"]
        writing_memory.remember_draft(db, article, template, variants)
        _save_generated_variants(db, article, selected["id"], variants, writing_controls, payload.variant_count)
        db.commit()
        db.refresh(article)
        return _serialize_article(db, article)

    return await _generate_variants(
        db=db, save_first=save_first, emit=emit, asset_origin=asset_origin,
        topic=topic_dict,
        materials=materials,
        images=selected_images(db, materials, payload.report_image_ids),
        automatic_images=not payload.report_image_ids,
        template=writing_memory.writing_template(
            db, payload.memory_id, template, _serialize_template(template)
        ),
        personal_viewpoint=payload.personal_viewpoint,
        variant_count=payload.variant_count,
        fallback_title=topic.title,
        **writing_controls,
    )


async def regenerate_article_draft(
    db: Session,
    article_id: int,
    payload: StudioRegenerateRequest,
    emit: DraftEmitter | None = None,
    *, asset_origin: str,
) -> dict[str, Any]:
    article = _get_article(db, article_id)
    original_updated_at = article.updated_at

    target_template_id = payload.template_id or article.template_id
    if target_template_id is None:
        raise HTTPException(status_code=400, detail="请指定用于重新生成的启用模板")

    template = db.get(Template, target_template_id)
    if template is None:
        raise HTTPException(status_code=404, detail=f"模板 #{target_template_id} 不存在")
    if template.status != TemplateStatus.ACTIVE.value:
        raise HTTPException(
            status_code=400,
            detail="仅支持切换至「启用」状态的模板进行重新生成",
        )

    topic = db.get(TopicBriefing, article.topic_id) if article.topic_id else None
    topic_dict = (
        {
            "id": topic.id,
            "title": topic.title,
            "one_line_summary": topic.one_line_summary,
            "why_worth_writing": topic.why_worth_writing,
        }
        if topic is not None
        else {
            "id": None,
            "title": article.title,
            "one_line_summary": article.title,
            "why_worth_writing": "",
        }
    )

    materials: list[Material] = []
    if payload.material_ids is not None and len(payload.material_ids) > 0:
        materials = _fetch_materials_ordered(db, payload.material_ids)
        if len(materials) != len(set(payload.material_ids)):
            raise HTTPException(409, "部分所选素材已失效，请刷新后重新选择信源。")
    else:
        cited_ids = [
            cite["material_id"]
            for cite in (article.citations or [])
            if isinstance(cite, dict) and isinstance(cite.get("material_id"), int)
        ]
        if cited_ids:
            materials = _fetch_materials_ordered(db, cited_ids)
        elif topic is not None:
            materials = _get_topic_linked_materials(db, topic.id)

    if not materials:
        materials = list(
            db.scalars(
                select(Material).where(Material.fetched_at >= pool_start()).order_by(Material.fetched_at.desc(), Material.id.desc()).limit(3)
            ).all()
        )
    if not materials:
        raise HTTPException(status_code=400, detail="缺少可用参考素材，无法重新生成初稿")

    viewpoint = (
        payload.personal_viewpoint
        if payload.personal_viewpoint is not None
        else (article.personal_viewpoint or "")
    )
    instruction = payload.instruction or ""

    writing_controls = {"length_preset": payload.length_preset, "style_preset": payload.style_preset}

    def save_first(variants: list[dict[str, Any]], batch: article_assets.ImageBatch) -> dict[str, Any]:
        selected = variants[0]
        article = _lock_article(db, article_id, original_updated_at)
        old = _read_studio_state(db, _variants_key(article_id))
        previous_images = article_assets.draft_references(
            article_id, article.content_markdown, _state_items(old)
        )
        previous_images.update(old.get("pending_images", []))
        _store_variant_images(db, article_id, variants, batch)
        article.template_id = template.id
        _copy_variant_to_article(article, selected)
        article.personal_viewpoint = viewpoint
        article.generation_count = (article.generation_count or 1) + 1
        article.updated_at = utcnow()

        writing_memory.remember_draft(db, article, template, variants)
        removed = _save_generated_variants(
            db, article, selected["id"], variants, writing_controls, payload.variant_count, previous_images
        )
        _write_studio_state(db, _annotations_key(article.id), {"items": []})
        db.commit()
        db.refresh(article)
        result = _serialize_article(db, article)
        if removed:
            result["released_images"] = sorted(removed)
        return result

    return await _generate_variants(
        db=db, save_first=save_first, emit=emit, asset_origin=asset_origin, article_id=article_id,
        topic=topic_dict,
        materials=materials,
        images=selected_images(db, materials, payload.report_image_ids),
        automatic_images=not payload.report_image_ids,
        template=writing_memory.writing_template(
            db, payload.memory_id, template, _serialize_template(template)
        ),
        personal_viewpoint=viewpoint,
        instruction=instruction,
        variant_count=payload.variant_count,
        fallback_title=article.title,
        **writing_controls,
    )


async def _lock_for_edit(
    db: Session, article_id: int, expected: datetime | None, body: str | None, base: str
) -> tuple[Article, str | None]:
    if not body or not article_assets.has_external_images(body):
        return _lock_article(db, article_id, expected), body
    # Also cover Markdown edits, legacy tabs and retryable downloads. The picker
    # already supplies a local URL, so the common case needs no additional reads.
    batch = article_assets.ImageBatch(
        base, _image_sources(db, article_id, base), article_assets.stored_keys(db, article_id)
    )
    await batch.prepare([body])
    article = _lock_article(db, article_id, expected)
    return article, article_assets.replace(body, batch.persist(db, article_id))


async def save_article_edits(
    db: Session,
    article_id: int,
    payload: StudioArticleSaveRequest,
    base: str,
    restore_data: bytes | None = None,
) -> dict[str, Any]:
    article, payload.content_markdown = await _lock_for_edit(
        db, article_id, payload.expected_updated_at, payload.content_markdown, base
    )
    previous = article.content_markdown
    if restore_data is not None:
        article_assets.restore(db, article_id, payload.content_markdown or "", restore_data)
    updates = payload.model_dump(exclude_none=True, mode="json")
    for field, value in updates.items():
        setattr(article, field, value)

    article.updated_at = utcnow()
    state = _read_studio_state(db, _variants_key(article_id))
    variants = _state_items(state)
    selected_id = state.get("selected_variant_id")
    selected = _find_variant(variants, selected_id)
    if selected is not None:
        selected.update({field: getattr(article, field) for field in _VARIANT_EDIT_FIELDS})
        writing_controls = _writing_controls(state)
        _refresh_variant_quality(db, article, selected, writing_controls["length_preset"])
        _write_studio_state(db, _variants_key(article_id), {**state, "items": variants})
    return _commit_editor_changes(db, article, previous, variants, restored=restore_data is not None)


def _commit_editor_changes(
    db: Session, article: Article, previous: str, variants: list[dict], *, restored: bool = False,
) -> dict[str, Any]:
    article_id = article.id
    removed = article_assets.release(
        db, article_id, article_assets.references(article_id, previous),
        article.content_markdown, variants, allow_undo=True,
    )
    db.commit()
    result = _serialize_article(db, article)
    if removed or restored:
        result["released_images"] = sorted(removed)
        result["images"] = _load_article_images(db, article_id)
    return result


async def select_article_variant(
    db: Session, article_id: int, payload: StudioSelectVariantRequest, base: str
) -> dict[str, Any]:
    article, payload.current_content_markdown = await _lock_for_edit(
        db, article_id, payload.expected_updated_at, payload.current_content_markdown, base
    )
    state = _read_studio_state(db, _variants_key(article_id))
    variants = _state_items(state)
    target = _find_variant(variants, payload.variant_id)
    if target is None:
        raise HTTPException(status_code=404, detail=f"稿件方案 {payload.variant_id} 不存在")

    writing_controls = _writing_controls(state)
    selected = _find_variant(variants, state.get("selected_variant_id"))
    if selected is not None:
        for field in _VARIANT_EDIT_FIELDS:
            edit = getattr(payload, f"current_{field}")
            selected[field] = getattr(article, field) if edit is None else edit
        _refresh_variant_quality(db, article, selected, writing_controls["length_preset"])

    previous = article.content_markdown
    _copy_variant_to_article(article, target)
    article.updated_at = utcnow()
    _write_studio_state(db, _variants_key(article_id), {
        **state, "selected_variant_id": target["id"], "items": variants,
    })
    return _commit_editor_changes(db, article, previous, variants)


def list_article_annotations(db: Session, article_id: int) -> list[dict[str, Any]]:
    _get_article(db, article_id)
    return _state_items(_read_studio_state(db, _annotations_key(article_id)))


def create_article_annotation(
    db: Session, article_id: int, payload: StudioAnnotationCreateRequest
) -> dict[str, Any]:
    _lock_article(db, article_id)
    variant_id = payload.variant_id
    if variant_id is None:
        variant_id = _read_studio_state(db, _variants_key(article_id)).get("selected_variant_id")
    now = utcnow().isoformat()
    annotation = {
        **payload.model_dump(),
        "id": f"ann_{uuid.uuid4().hex[:10]}",
        "variant_id": variant_id,
        "comment": payload.comment.strip(),
        "status": "open",
        "revised_text": "",
        "revision_reason": "",
        "created_at": now,
        "updated_at": now,
    }
    annotations = list_article_annotations(db, article_id)
    _write_studio_state(db, _annotations_key(article_id), {"items": [*annotations, annotation]})
    db.commit()
    return annotation


def _find_annotation(
    annotations: list[dict[str, Any]], annotation_id: str
) -> dict[str, Any]:
    for annotation in annotations:
        if annotation["id"] == annotation_id:
            return annotation
    raise HTTPException(status_code=404, detail=f"标注 {annotation_id} 不存在")


def delete_article_annotation(db: Session, article_id: int, annotation_id: str) -> dict[str, Any]:
    _lock_article(db, article_id)
    annotations = list_article_annotations(db, article_id)
    annotations.remove(_find_annotation(annotations, annotation_id))
    _write_studio_state(db, _annotations_key(article_id), {"items": annotations})
    db.commit()
    return {"deleted": True, "id": annotation_id, "annotations": annotations}


def _resolve_annotation_span(
    working: str, annotation: dict[str, Any]
) -> tuple[int, int] | None:
    start = annotation["start_offset"]
    end = annotation["end_offset"]
    selected_text = annotation["selected_text"]
    if working[start:end] == selected_text:
        return start, end

    nearest = None
    position = working.find(selected_text)
    while position >= 0:
        if nearest is None or abs(position - start) < abs(nearest - start):
            nearest = position
        if position >= start:
            break
        position = working.find(selected_text, position + 1)
    return (nearest, nearest + len(selected_text)) if nearest is not None else None


def _annotation_revision_context(
    db: Session, article: Article, variant: dict[str, Any] | None
) -> dict[str, Any]:
    template = db.get(Template, article.template_id) if article.template_id else None
    citations = variant["citations"] if variant is not None else article.citations
    cited_ids = [
        citation["material_id"]
        for citation in citations or []
        if isinstance(citation, dict) and isinstance(citation.get("material_id"), int)
    ]
    materials = {
        material.id: _material_to_llm_dict(material)
        for material in _fetch_materials_ordered(db, cited_ids)
    }
    return {
        "template": _serialize_template(template) if template is not None else None,
        "article_title": variant["title"] if variant is not None else article.title,
        "materials": [
            {**materials[citation["material_id"]], "ref_index": citation.get("ref_index") or index}
            for index, citation in enumerate(citations or [], start=1)
            if isinstance(citation, dict)
            and isinstance(citation.get("material_id"), int)
            and citation["material_id"] in materials
        ],
    }


async def _revise_annotated_span(
    *,
    working: str,
    span: tuple[int, int],
    annotation: dict[str, Any],
    annotations: list[dict[str, Any]],
    variant_id: str | None,
    revision_context: dict[str, Any],
    comment: str,
) -> str:
    start, end = span
    result = await get_llm_client().revise_selection(
        selected_text=working[start:end],
        comment=comment,
        context_before=working[max(0, start - _ANNOTATION_CONTEXT_CHARS) : start],
        context_after=working[end : end + _ANNOTATION_CONTEXT_CHARS],
        **revision_context,
    )
    revised_text = result["revised_text"]
    if not re.search(r"\[\d+\]", working[start:end]):
        revised_text = without_sources(revised_text) or working[start:end]
    delta = len(revised_text) - (end - start)
    now = utcnow().isoformat()
    annotation.update(
        {
            "comment": comment,
            "status": "applied",
            "start_offset": start,
            "end_offset": start + len(revised_text),
            "revised_text": revised_text,
            "revision_reason": result["reason"],
            "updated_at": now,
        }
    )
    if delta:
        for other in annotations:
            if other["status"] != "open" or other["start_offset"] < end:
                continue
            other_variant = other.get("variant_id")
            matches_unscoped = other_variant is None and (
                working[other["start_offset"] : other["end_offset"]] == other["selected_text"]
            )
            if other_variant == variant_id or matches_unscoped:
                other["start_offset"] += delta
                other["end_offset"] += delta
                other["updated_at"] = now
    return working[:start] + revised_text + working[end:]


def _persist_annotation_revisions(
    db: Session,
    *,
    article_id: int,
    expected_updated_at: datetime,
    original_annotations: list[dict[str, Any]],
    annotations: list[dict[str, Any]],
    content_markdown: str,
    variant_id: str | None,
) -> Article:
    article = _lock_article(db, article_id, expected_updated_at)
    if list_article_annotations(db, article_id) != original_annotations:
        raise HTTPException(status_code=409, detail="稿件标注已更新，请刷新后重试")
    variant_state = _read_studio_state(db, _variants_key(article_id))
    active_variant_id = variant_state.get("selected_variant_id")
    variants = _state_items(variant_state)
    target = _find_variant(variants, variant_id)
    if target is None or variant_id == active_variant_id:
        article.content_markdown = content_markdown
    if target is not None:
        target["content_markdown"] = content_markdown
        writing_controls = _writing_controls(variant_state)
        _refresh_variant_quality(db, article, target, writing_controls["length_preset"])
        _write_studio_state(db, _variants_key(article_id), {**variant_state, "items": variants})
    article.updated_at = utcnow()
    writing_memory.record_ai_edits(db, article, variant_id, original_annotations, annotations)
    _write_studio_state(db, _annotations_key(article_id), {"items": annotations})
    db.commit()
    return article


async def apply_article_annotation(
    db: Session, article_id: int, annotation_id: str, payload: StudioAnnotationApplyRequest
) -> dict[str, Any]:
    article = _get_article(db, article_id)
    original_updated_at = article.updated_at
    original_annotations = list_article_annotations(db, article_id)
    annotations = [dict(annotation) for annotation in original_annotations]
    annotation = _find_annotation(annotations, annotation_id)
    if annotation["status"] == "open":
        working = payload.content_markdown
        if working is None:
            working = article.content_markdown
        span = _resolve_annotation_span(working, annotation)
        if span is None:
            raise HTTPException(status_code=409, detail=_ANNOTATION_SPAN_NOT_FOUND)

        active_id = _read_studio_state(db, _variants_key(article_id)).get("selected_variant_id")
        working = await _revise_annotated_span(
            working=working,
            span=span,
            annotation=annotation,
            annotations=annotations,
            variant_id=active_id,
            revision_context=_annotation_revision_context(db, article, None),
            comment=(payload.comment or "").strip() or annotation["comment"],
        )
        article = _persist_annotation_revisions(
            db,
            article_id=article_id,
            expected_updated_at=original_updated_at,
            original_annotations=original_annotations,
            annotations=annotations,
            content_markdown=working,
            variant_id=active_id,
        )
    return {"article": _serialize_article(db, article), "annotation": annotation, "annotations": annotations}


async def apply_all_article_annotations(
    db: Session, article_id: int, payload: StudioAnnotationApplyAllRequest
) -> dict[str, Any]:
    article = _get_article(db, article_id)
    original_updated_at = article.updated_at
    variant_state = _read_studio_state(db, _variants_key(article_id))
    active_variant_id = variant_state.get("selected_variant_id")
    variant_id = payload.variant_id if payload.variant_id is not None else active_variant_id
    variant = _find_variant(_state_items(variant_state), variant_id)
    inactive_variant = variant if variant_id != active_variant_id else None
    working = payload.content_markdown
    if working is None:
        working = inactive_variant["content_markdown"] if inactive_variant else article.content_markdown

    original_annotations = list_article_annotations(db, article_id)
    annotations = [dict(annotation) for annotation in original_annotations]
    pending = [
        annotation
        for annotation in annotations
        if annotation["status"] == "open" and annotation.get("variant_id") == variant_id
    ]
    # Resolve the initial order against the working copy in case the editor moved paragraphs.
    pending.sort(
        key=lambda annotation: (_resolve_annotation_span(working, annotation) or (len(working),))[0]
    )
    applied_count = 0
    skipped_ids = []
    revision_context = _annotation_revision_context(db, article, inactive_variant) if pending else {}
    for annotation in pending:
        span = _resolve_annotation_span(working, annotation)
        if span is None:
            skipped_ids.append(annotation["id"])
            continue
        working = await _revise_annotated_span(
            working=working,
            span=span,
            annotation=annotation,
            annotations=annotations,
            variant_id=variant_id,
            revision_context=revision_context,
            comment=annotation["comment"],
        )
        applied_count += 1
    if applied_count:
        article = _persist_annotation_revisions(
            db,
            article_id=article_id,
            expected_updated_at=original_updated_at,
            original_annotations=original_annotations,
            annotations=annotations,
            content_markdown=working,
            variant_id=inactive_variant["id"] if inactive_variant else active_variant_id,
        )
    return {
        "article": _serialize_article(db, article),
        "annotations": annotations,
        "applied_count": applied_count,
        "skipped_ids": skipped_ids,
    }


def _render_inline_wechat(text: str) -> str:
    escaped = html_lib.escape(text)
    # Inline code
    escaped = re.sub(
        r"`([^`]+)`",
        (
            r'<code style="background:#F1F5F9;color:#4338CA;padding:2px 6px;'
            r'border-radius:4px;font-size:13px;">\1</code>'
        ),
        escaped,
    )
    # Bold
    escaped = re.sub(
        r"\*\*([^*]+)\*\*",
        r'<strong style="color:#0F172A;font-weight:700;">\1</strong>',
        escaped,
    )
    # Italic
    escaped = re.sub(r"\*([^*]+)\*", r"<em>\1</em>", escaped)
    # Markdown links [label](url)
    escaped = re.sub(
        r"\[([^\]]+)\]\((https?://[^\s)]+)\)",
        r'<a href="\2" style="color:#4F46E5;text-decoration:underline;">\1</a>',
        escaped,
    )
    # Citation markers [1], [2]
    escaped = re.sub(
        r"\[(\d+)\]",
        (
            r'<sup style="color:#4F46E5;font-weight:600;'
            r'font-size:11px;margin:0 2px;">[\1]</sup>'
        ),
        escaped,
    )
    return escaped


def _markdown_to_wechat_html(markdown_text: str) -> str:
    """Convert Markdown into clean inline-styled HTML compatible with WeChat MP editor."""
    lines = (markdown_text or "").splitlines()
    blocks: list[str] = []
    paragraph_buf: list[str] = []
    list_buf: list[str] = []
    list_tag: str | None = None

    def flush_paragraph() -> None:
        if paragraph_buf:
            joined = " ".join(paragraph_buf).strip()
            blocks.append(
                '<p style="margin:0 0 16px 0;font-size:15px;line-height:1.85;'
                f'color:#334155;letter-spacing:0.3px;">{_render_inline_wechat(joined)}</p>'
            )
            paragraph_buf.clear()

    def flush_list() -> None:
        nonlocal list_tag
        if list_buf and list_tag:
            items_html = "".join(
                f'<li style="margin:6px 0;line-height:1.75;color:#334155;">'
                f"{_render_inline_wechat(item)}</li>"
                for item in list_buf
            )
            blocks.append(
                f'<{list_tag} style="margin:0 0 16px 0;padding-left:22px;font-size:15px;">'
                f"{items_html}</{list_tag}>"
            )
            list_buf.clear()
            list_tag = None

    for raw_line in lines:
        line = raw_line.strip()
        if not line:
            flush_paragraph()
            flush_list()
            continue

        if re.match(r"^-{3,}$|^\*{3,}$", line):
            flush_paragraph()
            flush_list()
            blocks.append(
                '<hr style="border:none;border-top:1px solid #E2E8F0;margin:24px 0;" />'
            )
            continue

        if line.startswith("### "):
            flush_paragraph()
            flush_list()
            blocks.append(
                '<h3 style="margin:22px 0 10px 0;font-size:16px;font-weight:700;'
                f'color:#1E293B;">{_render_inline_wechat(line[4:].strip())}</h3>'
            )
            continue

        if line.startswith("## "):
            flush_paragraph()
            flush_list()
            blocks.append(
                '<h2 style="margin:28px 0 14px 0;padding-left:10px;'
                "border-left:4px solid #4F46E5;font-size:18px;font-weight:700;"
                f'color:#0F172A;line-height:1.4;">{_render_inline_wechat(line[3:].strip())}</h2>'
            )
            continue

        if line.startswith("# "):
            flush_paragraph()
            flush_list()
            blocks.append(
                '<h1 style="margin:0 0 20px 0;font-size:22px;font-weight:700;'
                f'color:#0F172A;line-height:1.35;">{_render_inline_wechat(line[2:].strip())}</h1>'
            )
            continue

        if line.startswith("> "):
            flush_paragraph()
            flush_list()
            blocks.append(
                '<blockquote style="margin:16px 0;padding:12px 16px;background:#F8FAFC;'
                "border-left:3px solid #6366F1;color:#475569;font-size:14px;"
                f'line-height:1.75;border-radius:0 6px 6px 0;">{_render_inline_wechat(line[2:].strip())}</blockquote>'
            )
            continue

        img_match = re.match(r"^!\[([^\]]*)\]\((\S+)\)$", line)
        if img_match:
            flush_paragraph()
            flush_list()
            img_alt = img_match.group(1).strip()
            img_url = img_match.group(2).strip()
            if is_safe_image_url(img_url):
                escaped_url = html_lib.escape(img_url, quote=True)
                escaped_alt = html_lib.escape(img_alt or "文章配图", quote=True)
                caption_html = (
                    f'<figcaption style="margin-top:8px;font-size:12px;color:#72706b;">'
                    f"{html_lib.escape(img_alt)}</figcaption>"
                    if img_alt
                    else ""
                )
                blocks.append(
                    '<figure style="margin:20px 0;text-align:center;">'
                    f'<img src="{escaped_url}" alt="{escaped_alt}" '
                    'style="max-width:100%;height:auto;border-radius:8px;display:block;margin:0 auto;" />'
                    f"{caption_html}</figure>"
                )
            continue

        ul_match = re.match(r"^[-*+]\s+(.*)$", line)
        if ul_match:
            flush_paragraph()
            if list_tag and list_tag != "ul":
                flush_list()
            list_tag = "ul"
            list_buf.append(ul_match.group(1).strip())
            continue

        ol_match = re.match(r"^\d+\.\s+(.*)$", line)
        if ol_match:
            flush_paragraph()
            if list_tag and list_tag != "ol":
                flush_list()
            list_tag = "ol"
            list_buf.append(ol_match.group(1).strip())
            continue

        flush_list()
        paragraph_buf.append(line)

    flush_paragraph()
    flush_list()

    inner = "\n".join(blocks)
    return (
        '<section style="font-family:-apple-system,BlinkMacSystemFont,\'PingFang SC\','
        "'Hiragino Sans GB','Microsoft YaHei',sans-serif;max-width:680px;"
        f'margin:0 auto;padding:8px 4px;color:#1E293B;">\n{inner}\n</section>'
    )


def _markdown_to_plain_text(markdown_text: str) -> str:
    text = re.sub(
        r"!\[([^\]]*)\]\([^)\s]+\)",
        lambda m: f"[配图：{m.group(1).strip() or '插图'}]",
        markdown_text or "",
    )
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"^>\s*", "", text, flags=re.MULTILINE)
    text = re.sub(r"\*\*([^*]+)\*\*", r"\1", text)
    text = re.sub(r"\*([^*]+)\*", r"\1", text)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\((https?://[^\s)]+)\)", r"\1 (\2)", text)
    return text.strip()


def export_article_wechat(db: Session, article_id: int) -> dict[str, Any]:
    article = db.get(Article, article_id)
    if article is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")

    html_output = _markdown_to_wechat_html(article.content_markdown)
    plain_text = _markdown_to_plain_text(article.content_markdown)
    return {
        "html": html_output,
        "plain_text": plain_text,
        "title": article.title,
    }


def _image_kv_key(article_id: int) -> str:
    return f"studio_images:{article_id}"


def _load_article_images(db: Session, article_id: int) -> list[dict[str, Any]]:
    row = db.get(RuntimeKV, _image_kv_key(article_id))
    if row is None or not isinstance(row.value, dict):
        return []
    raw_items = row.value.get("items")
    if not isinstance(raw_items, list):
        return []
    return [
        dict(item) for item in raw_items if isinstance(item, dict) and not item.get("is_placeholder")
    ][:MAX_IMAGES_PER_ARTICLE]


def list_article_images(db: Session, article_id: int) -> list[dict[str, Any]]:
    """Return previously generated AI images associated with an article."""
    if db.get(Article, article_id) is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{article_id} 不存在")
    return _load_article_images(db, article_id)


def _save_article_image_record(db: Session, article_id: int, record: dict[str, Any]) -> None:
    kv_key = _image_kv_key(article_id)
    now = utcnow()
    row = db.get(RuntimeKV, kv_key)
    existing: list[dict[str, Any]] = []
    if row is not None and isinstance(row.value, dict) and isinstance(row.value.get("items"), list):
        existing = [dict(item) for item in row.value["items"] if isinstance(item, dict)]

    updated_items = [record, *existing][:MAX_IMAGES_PER_ARTICLE]
    if row is None:
        try:
            db.add(RuntimeKV(key=kv_key, value={"items": updated_items}, updated_at=now))
            db.commit()
        except IntegrityError:
            db.rollback()
            row = db.get(RuntimeKV, kv_key)
            if row is not None:
                prev_items = (
                    list(row.value.get("items", []))
                    if isinstance(row.value, dict)
                    else []
                )
                row.value = {"items": [record, *prev_items][:MAX_IMAGES_PER_ARTICLE]}
                row.updated_at = now
                db.commit()
    else:
        row.value = {"items": updated_items}
        row.updated_at = now
        db.commit()


async def generate_studio_image(
    db: Session,
    payload: StudioImageGenerateRequest,
    *,
    asset_base: str = "",
) -> dict[str, Any]:
    """Generate an AI illustration and optionally save to article gallery."""
    if payload.aspect_ratio not in SUPPORTED_IMAGE_RATIOS:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的图片比例: {payload.aspect_ratio}",
        )
    if payload.style not in SUPPORTED_IMAGE_STYLES:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的配图风格: {payload.style}",
        )
    if payload.usage not in SUPPORTED_IMAGE_USAGES:
        raise HTTPException(
            status_code=400,
            detail=f"不支持的配图用途: {payload.usage}",
        )

    if payload.article_id is not None and db.get(Article, payload.article_id) is None:
        raise HTTPException(status_code=404, detail=f"稿件 #{payload.article_id} 不存在")

    client = get_image_generator_client()
    prompt = payload.prompt
    if payload.cover_icon_id:
        if payload.usage != "cover":
            raise HTTPException(400, "产品图标仅用于封面。")
        # Fetch before billing. Only the background is generated, never the verified mark.
        source, icon = await cover_icons.prepare(payload.cover_icon_id)
        prompt = (
            "只生成封面背景，以下文字仅提供主题和氛围。"
            f"主题素材：{payload.prompt}\n"
            f"前景图标的主色为 {cover_icons.palette(icon)}，以这些色彩点缀背景，保持明暗对比。"
            "产品图标将由排版程序另行叠加。画面中心留出低对比的干净空间，"
            "视觉元素分布在左右两侧，重点保持在中间横带。"
            "不要绘制任何图标、Logo、文字、字母、应用界面、边框或占位框。"
        )
    result = await client.generate_image(
        prompt=prompt,
        style=payload.style,
        aspect_ratio=payload.aspect_ratio,
        usage=payload.usage,
        alt_text=payload.alt_text or payload.prompt[:80],
    )
    if payload.cover_icon_id:
        await cover_icons.compose(result, icon)
        result["prompt"] = payload.prompt
        result["cover_icon"] = source
    result["article_id"] = payload.article_id

    if payload.article_id is not None:
        # Keep large image payloads out of the article, its variants and gallery JSON.
        url = result["image_url"]
        if asset_base and url.startswith("https://"):
            item = await article_assets.fetch_image(url)
            if item:
                batch = article_assets.ImageBatch(asset_base.split("/api/v1/")[0], {url: ""})
                batch.files[url] = item
                _lock_article(db, payload.article_id)
                result["image_url"] = batch.persist(db, payload.article_id)[url]
                article_assets.hold_asset(db, payload.article_id, url)
                result["markdown_snippet"] = result["markdown_snippet"].replace(url, result["image_url"])
        if asset_base and url.startswith("data:image/"):
            image_id = result["id"]
            db.add(RuntimeKV(
                key=f"ai_image:{payload.article_id}:{image_id}",
                value={"data": url.split(",", 1)[1]},
            ))
            result["image_url"] = f"{asset_base}/{image_id}"
            result["markdown_snippet"] = result["markdown_snippet"].replace(url, result["image_url"])
        _lock_article(db, payload.article_id)
        _save_article_image_record(db, payload.article_id, result)

    return result
