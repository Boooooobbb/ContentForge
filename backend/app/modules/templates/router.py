"""FastAPI router for Module 3: Templates (模板库)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.responses import ok
from app.modules.templates import service
from app.modules.templates.schemas import (
    TemplateCreate,
    TemplateDeconstructRequest,
    TemplateExtractRequest,
    TemplateFetchUrlRequest,
    TemplateStatusUpdate,
    TemplateUpdate,
    TrialPreviewRequest,
)

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_templates(
    db: DbSession,
    category: Annotated[str | None, Query()] = None,
    status: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """List templates with optional category & status filters."""
    return ok(service.list_templates(db, category=category, status=status))


@router.post("")
def create_template(
    payload: TemplateCreate,
    db: DbSession,
) -> dict[str, Any]:
    """Create a template (defaults to draft_pending for calibration & validation)."""
    return ok(service.create_template(db, payload))


@router.post("/extract")
async def extract_template(payload: TemplateExtractRequest) -> dict[str, Any]:
    """AI reverse-extract structural skeleton from 1-3 benchmark articles."""
    return ok(await service.extract_template_skeleton(payload))


@router.post("/fetch-url")
async def fetch_article_url(payload: TemplateFetchUrlRequest) -> dict[str, Any]:
    """Fetch and inspect a WeChat/public article URL structure without bypassing gates."""
    return ok(await service.fetch_article_url_for_template(payload))


@router.post("/deconstruct-url")
async def deconstruct_article_url(payload: TemplateDeconstructRequest) -> dict[str, Any]:
    """Deconstruct a WeChat/public article URL or pasted text into a 4-genre template."""
    return ok(await service.deconstruct_article_to_template(payload))


@router.post("/seed-presets")
def seed_preset_templates(db: DbSession) -> dict[str, Any]:
    """Idempotently import the 4 built-in article-deconstruct genre presets."""
    return ok(service.seed_preset_templates(db))


@router.get("/{template_id}")
def get_template(
    template_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Retrieve a single template by ID."""
    return ok(service.get_template(db, template_id))


@router.put("/{template_id}")
def update_template(
    template_id: int,
    payload: TemplateUpdate,
    db: DbSession,
) -> dict[str, Any]:
    """Update template skeleton and IP-bound style constraints."""
    return ok(service.update_template(db, template_id, payload))


@router.patch("/{template_id}/status")
def update_template_status(
    template_id: int,
    payload: TemplateStatusUpdate,
    db: DbSession,
) -> dict[str, Any]:
    """Transition template status (draft_pending | active | disabled)."""
    return ok(service.update_template_status(db, template_id, payload))


@router.delete("/{template_id}")
def delete_template(
    template_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Delete a template by ID."""
    return ok(service.delete_template(db, template_id))


@router.post("/{template_id}/trial-preview")
async def trial_preview(
    template_id: int,
    payload: TrialPreviewRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Run a historical-topic trial preview before enabling a template."""
    return ok(await service.run_trial_preview(db, template_id, payload.topic_id))
