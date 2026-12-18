"""FastAPI router for Module 1: Sources (信息源管理)."""

from __future__ import annotations

import base64
import hmac
import time
from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Header, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import get_db
from app.core.responses import ok
from app.modules.sources import report_cache, service, stories
from app.modules.sources.report_cache import SyncSession
from app.modules.sources.scheduler import sources_scheduler
from app.modules.sources.schemas import (
    ManualMaterialCreate,
    MaterialUpdate,
    OpmlImportRequest,
    ParseUrlRequest,
    SchedulerToggleRequest,
    SourceCreate,
    SourceUpdate,
    TestFeedRequest,
)

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_sources(
    db: DbSession,
    source_type: Annotated[str | None, Query()] = None,
    is_active: Annotated[bool | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    sort_by: Annotated[str | None, Query()] = None,
) -> dict[str, Any]:
    """List configured sources with material counts, schedule status, health, filter & sort."""
    return ok(
        service.list_sources(
            db,
            source_type=source_type,
            is_active=is_active,
            q=q,
            sort_by=sort_by,
        )
    )


@router.post("")
def create_source(
    payload: SourceCreate,
    db: DbSession,
) -> dict[str, Any]:
    """Create a new RSS or manual source."""
    return ok(service.create_source(db, payload))


@router.get("/health-summary")
def get_health_summary(db: DbSession) -> dict[str, Any]:
    """Team source health and the last daily retention results."""
    return ok(service.get_health_summary(db))


@router.post("/opml/import")
def import_opml(
    payload: OpmlImportRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Batch-import RSS subscriptions from OPML 1.0/2.0 XML."""
    return ok(service.import_opml(db, payload))


@router.get("/opml/export")
def export_opml(db: DbSession) -> dict[str, Any]:
    """Export current RSS subscriptions as OPML 2.0 XML."""
    return ok(service.export_opml(db))


@router.post("/test-feed")
async def test_feed(payload: TestFeedRequest) -> dict[str, Any]:
    """Test RSS/Atom feed connectivity and preview latest entries without saving."""
    return ok(await service.test_feed_endpoint(payload.url))


@router.post("/fetch-all")
async def fetch_all_sources(db: SyncSession) -> dict[str, Any]:
    """Fetch materials concurrently from all active RSS sources."""
    return ok(await service.fetch_all_active_sources(db))


@router.post("/fetch-due")
async def fetch_due_sources(db: SyncSession) -> dict[str, Any]:
    """Fetch only active RSS sources that are currently due based on interval."""
    sources_scheduler.ensure_started_if_enabled()
    return ok(await service.fetch_due_sources(db))


@router.post("/cron/fetch-due")
async def cron_fetch_due_sources(
    db: SyncSession,
    authorization: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    """CRON_SECRET-protected endpoint for external or scheduled cloud RSS fetches."""
    secret = (settings.CRON_SECRET or "").strip()
    expected = f"Bearer {secret}"
    if not secret or not authorization or not hmac.compare_digest(authorization, expected):
        raise HTTPException(status_code=401, detail="Unauthorized")
    return ok(await service.fetch_due_sources(db))


@router.get("/scheduler/status")
async def get_scheduler_status(db: DbSession) -> dict[str, Any]:
    """Return built-in periodic fetch scheduler status (auto-resumes if persisted enabled)."""
    sources_scheduler.ensure_started_if_enabled(db=db)
    return ok(service.get_scheduler_status(db))


@router.post("/scheduler/toggle")
async def toggle_scheduler(
    payload: SchedulerToggleRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Enable/disable periodic RSS fetching and optionally update tick interval."""
    return ok(
        service.toggle_scheduler(
            db,
            enabled=payload.enabled,
            tick_seconds=payload.tick_seconds,
        )
    )


@router.get("/materials")
def list_materials(
    db: DbSession,
    source_id: Annotated[int | None, Query()] = None,
    q: Annotated[str | None, Query()] = None,
    tag: Annotated[str | None, Query()] = None,
    hours: Annotated[int | None, Query(ge=1, le=720)] = None,
    only_manual: Annotated[bool, Query()] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    include_content: Annotated[bool, Query()] = True,
) -> dict[str, Any]:
    """List raw materials from the deduplicated pool with search, tag & time filters."""
    return ok(
        service.list_materials(
            db,
            source_id=source_id,
            q=q,
            tag=tag,
            hours=hours,
            only_manual=only_manual,
            limit=limit,
            include_content=include_content,
        )
    )


@router.get("/materials/{material_id}/story")
async def get_story(
    material_id: int, db: DbSession, response: Response, refresh: bool = False
) -> dict[str, Any]:
    started = time.monotonic()
    data = await stories.story(db, material_id, refresh=refresh, cache_response=True)
    response.headers["Server-Timing"] = f"timeline;dur={(time.monotonic() - started) * 1000:.0f}"
    response.headers["Cache-Control"] = "no-store" if refresh else "private, no-cache"
    return ok(data)


@router.get("/reports/{key}")
async def get_report(key: str, response: Response, db: DbSession) -> dict[str, Any]:
    data = report_cache.display_briefs(db, [key]).get(key)
    if not data:
        db.rollback()
        data = await stories.brief(key)
    response.headers["Cache-Control"] = "private, no-cache"
    return ok(data)


@router.get("/previews/{key}")
def report_preview(key: str, db: DbSession) -> Response:
    data = report_cache.thumbnails(db, [key]).get(key)
    if not data:
        raise HTTPException(404, "图片预览已过期")
    return Response(base64.b64decode(data), media_type="image/webp",
                    headers={"Cache-Control": "private, max-age=3600"})


@router.post("/materials/{material_id}/reports")
async def choose_reports(
    material_id: int, db: DbSession,
    keys: Annotated[list[str], Body(min_length=1, max_length=stories.REPORT_LIMIT)]
) -> dict[str, Any]:
    return ok(await stories.select_reports(db, material_id, keys))


@router.get("/materials/{material_id}")
def get_material(
    material_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Retrieve full detail (including full content) for a single raw material."""
    return ok(service.get_material(db, material_id))


@router.post("/materials/parse-url")
async def parse_material_url(payload: ParseUrlRequest) -> dict[str, Any]:
    """SSRF-safely fetch and extract title, summary, content, and tags from a webpage."""
    return ok(await service.parse_url_endpoint(payload.url))


@router.post("/materials/manual")
async def create_manual_material(
    payload: ManualMaterialCreate,
    db: DbSession,
) -> dict[str, Any]:
    """Manually ingest a material (with optional auto URL extract) and optional jump-to-topic."""
    return ok(await service.create_manual_material(db, payload))


@router.put("/materials/{material_id}")
def update_material(
    material_id: int,
    payload: MaterialUpdate,
    db: DbSession,
) -> dict[str, Any]:
    """Edit an existing raw material in-place and recompute dedup fingerprints."""
    return ok(service.update_material(db, material_id, payload))


@router.delete("/materials/{material_id}")
def delete_material(
    material_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Delete a material from the raw material pool."""
    return ok(service.delete_material(db, material_id))


@router.post("/materials/{material_id}/to-topic")
def material_to_topic(
    material_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Convert any existing pool material into a jump-queue manual topic for Studio."""
    return ok(service.material_to_topic(db, material_id))


@router.post("/materials/{material_id}/enrich-content")
async def enrich_material_content(
    material_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Fetch original article URL and enrich existing material with full readable text."""
    return ok(await service.enrich_material_content(db, material_id))


@router.put("/{source_id}")
def update_source(
    source_id: int,
    payload: SourceUpdate,
    db: DbSession,
) -> dict[str, Any]:
    """Update an existing source."""
    return ok(service.update_source(db, source_id, payload))


@router.delete("/{source_id}")
def delete_source(
    source_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Delete a source by ID."""
    return ok(service.delete_source(db, source_id))


@router.patch("/{source_id}/toggle")
def toggle_source(
    source_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Toggle active status of a source."""
    return ok(service.toggle_source(db, source_id))


@router.post("/{source_id}/fetch")
async def fetch_source(
    source_id: int,
    db: SyncSession,
) -> dict[str, Any]:
    """Fetch & deduplicate RSS/Atom items for a single source."""
    return ok(await service.fetch_source(db, source_id))
