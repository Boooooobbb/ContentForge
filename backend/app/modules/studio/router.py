"""FastAPI router for Module 4: Studio (成稿工作台)."""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Form, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.image_gen import decode_image, get_image_config_status
from app.core.models import ArticleImage, RuntimeKV
from app.core.responses import ok
from app.core.team_auth import sign_export_images
from app.modules.studio import article_assets, cover_icons, image_recommendations, service
from app.modules.studio.schemas import (
    ArchiveImageRequest,
    ImageRecommendationRequest,
    StudioAnnotationApplyAllRequest,
    StudioAnnotationApplyRequest,
    StudioAnnotationCreateRequest,
    StudioArticleSaveRequest,
    StudioGenerateRequest,
    StudioImageGenerateRequest,
    StudioRegenerateRequest,
    StudioSelectVariantRequest,
)

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]


@router.get("/prompt-presets")
def get_prompt_presets() -> dict[str, Any]:
    return ok(service.get_prompt_presets())


@router.get("/context")
def get_studio_context(
    db: DbSession,
    topic_id: Annotated[int | None, Query()] = None,
    article_id: Annotated[int | None, Query()] = None,
    include_recent_content: Annotated[bool, Query()] = True,
) -> dict[str, Any]:
    """Load active templates, resolved topic, reference materials, and optional article."""
    return ok(
        service.get_studio_context(
            db,
            topic_id=topic_id,
            article_id=article_id,
            include_recent_content=include_recent_content,
        )
    )


@router.get("/events/{material_id}/image-candidates")
async def prepare_images(material_id: int, db: DbSession) -> dict[str, Any]:
    return ok(await image_recommendations.prepare(db, material_id))


@router.post("/events/{material_id}/recommend-images")
async def recommend_images(
    material_id: int, payload: ImageRecommendationRequest, db: DbSession, response: Response
) -> dict[str, Any]:
    return ok(await image_recommendations.recommend(db, material_id, payload, response))


def _draft_stream(
    generate: Callable[[service.DraftEmitter], Awaitable[dict[str, Any]]],
) -> StreamingResponse:
    async def events() -> AsyncIterator[str]:
        queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue()

        async def run() -> None:
            try:
                await generate(queue.put_nowait)
                queue.put_nowait({"done": True})
            except HTTPException as exc:
                queue.put_nowait({"error": exc.detail})
            except Exception:
                logging.getLogger(__name__).exception("Draft generation failed")
                queue.put_nowait({"error": "生成中断，请在稿件列表查看已保存的方案。"})

        task = asyncio.create_task(run())
        try:
            yield "\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=12)
                except TimeoutError:
                    yield "\n"
                    continue
                yield json.dumps(event, ensure_ascii=False) + "\n"
                if "done" in event or "error" in event:
                    break
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    return StreamingResponse(
        events(), media_type="application/x-ndjson",
        headers={"Cache-Control": "private, no-store, no-transform", "X-Accel-Buffering": "no"},
    )


@router.post("/generate", response_model=None)
async def generate_draft(
    payload: StudioGenerateRequest,
    db: DbSession,
    request: Request,
    stream: bool = False,
) -> dict[str, Any] | StreamingResponse:
    """Generate a traceable first draft using an active template and selected materials."""
    base = article_assets.origin(request)
    if stream:
        return _draft_stream(lambda emit: service.generate_article_draft(db, payload, emit, asset_origin=base))
    return ok(await service.generate_article_draft(db, payload, asset_origin=base))


@router.post("/articles/{article_id}/regenerate", response_model=None)
async def regenerate_draft(
    article_id: int,
    payload: StudioRegenerateRequest,
    db: DbSession,
    request: Request,
    stream: bool = False,
) -> dict[str, Any] | StreamingResponse:
    """Micro-loop regeneration: switch template or refine viewpoint/instruction."""
    base = article_assets.origin(request)
    if stream:
        return _draft_stream(lambda emit: service.regenerate_article_draft(
            db, article_id, payload, emit, asset_origin=base
        ))
    return ok(await service.regenerate_article_draft(db, article_id, payload, asset_origin=base))


@router.put("/articles/{article_id}")
async def save_article(
    article_id: int,
    payload: StudioArticleSaveRequest,
    db: DbSession,
    request: Request,
) -> dict[str, Any]:
    """Save editor revisions and article status transitions."""
    return ok(await service.save_article_edits(db, article_id, payload, article_assets.origin(request)))


@router.post("/articles/{article_id}/restore-image")
async def restore_image(
    article_id: int, db: DbSession, request: Request, image: UploadFile,
    expected_updated_at: Annotated[datetime, Form()], content_markdown: Annotated[str, Form()],
) -> dict[str, Any]:
    payload = StudioArticleSaveRequest(
        expected_updated_at=expected_updated_at, content_markdown=content_markdown,
    )
    data = await image.read(4_000_001)
    if len(data) > 4_000_000:
        raise HTTPException(413, "图片过大，无法撤销。")
    return ok(await service.save_article_edits(
        db, article_id, payload, article_assets.origin(request), restore_data=data
    ))


@router.post("/articles/{article_id}/select-variant")
async def select_variant(
    article_id: int, payload: StudioSelectVariantRequest, db: DbSession, request: Request
) -> dict[str, Any]:
    return ok(await service.select_article_variant(db, article_id, payload, article_assets.origin(request)))


@router.get("/articles/{article_id}/report-images")
def list_report_images(article_id: int, db: DbSession, request: Request) -> dict[str, Any]:
    return ok(service.list_report_images(db, article_id, article_assets.origin(request)))


@router.post("/articles/{article_id}/assets")
async def archive_image(
    article_id: int, payload: ArchiveImageRequest, db: DbSession, request: Request,
) -> dict[str, Any]:
    url = await service.archive_image(db, article_id, payload, article_assets.origin(request))
    return ok({"url": url})


@router.post("/articles/{article_id}/archive-images")
async def archive_existing_images(
    article_id: int, expected_updated_at: datetime, db: DbSession, request: Request,
) -> dict[str, Any]:
    return ok(await service.archive_existing_images(
        db, article_id, expected_updated_at, article_assets.origin(request)
    ))


@router.get("/articles/{article_id}/assets/{key}")
def read_article_image(article_id: int, key: str, db: DbSession) -> Response:
    image = db.get(ArticleImage, (article_id, key))
    if not image:
        raise HTTPException(404, "稿件图片不存在。")
    return Response(image.data, media_type=image.mime, headers={
        "Cache-Control": "private, no-cache",
        "X-Content-Type-Options": "nosniff",
    })


@router.get("/articles/{article_id}/annotations")
def list_annotations(article_id: int, db: DbSession) -> dict[str, Any]:
    return ok(service.list_article_annotations(db, article_id))


@router.post("/articles/{article_id}/annotations")
def create_annotation(
    article_id: int, payload: StudioAnnotationCreateRequest, db: DbSession
) -> dict[str, Any]:
    return ok(service.create_article_annotation(db, article_id, payload))


@router.delete("/articles/{article_id}/annotations/{annotation_id}")
def delete_annotation(article_id: int, annotation_id: str, db: DbSession) -> dict[str, Any]:
    return ok(service.delete_article_annotation(db, article_id, annotation_id))


@router.post("/articles/{article_id}/annotations/apply-all")
async def apply_all_annotations(
    article_id: int, payload: StudioAnnotationApplyAllRequest, db: DbSession
) -> dict[str, Any]:
    return ok(await service.apply_all_article_annotations(db, article_id, payload))


@router.post("/articles/{article_id}/annotations/{annotation_id}/apply")
async def apply_annotation(
    article_id: int, annotation_id: str, payload: StudioAnnotationApplyRequest, db: DbSession
) -> dict[str, Any]:
    return ok(await service.apply_article_annotation(db, article_id, annotation_id, payload))


@router.post("/articles/{article_id}/export-wechat")
def export_wechat(
    article_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Export article Markdown as WeChat Official Account inline-styled HTML and plain text."""
    result = service.export_article_wechat(db, article_id)
    result["html"] = sign_export_images(result["html"])
    return ok(result)


@router.get("/cover-icons")
async def search_cover_icons(
    product: Annotated[str, Query(min_length=1, max_length=64)],
) -> dict[str, Any]:
    return ok(await cover_icons.search(product))


@router.get("/image-config")
def get_studio_image_config() -> dict[str, Any]:
    """Return image generation mode & supported ratios/styles (never exposes API keys)."""
    return ok(get_image_config_status())


@router.get("/articles/{article_id}/images")
def list_article_images(
    article_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """List saved generated images associated with a Studio article."""
    return ok(service.list_article_images(db, article_id))


@router.get("/articles/{article_id}/images/{image_id}")
def read_generated_image(article_id: int, image_id: str, db: DbSession) -> Response:
    row = db.get(RuntimeKV, f"ai_image:{article_id}:{image_id}")
    if not row:
        raise HTTPException(404, "图片不存在。")
    mime, content = decode_image(row.value["data"])
    return Response(content, media_type=mime, headers={
        "Cache-Control": "private, no-cache", "X-Content-Type-Options": "nosniff",
    })


@router.post("/generate-image")
async def generate_studio_image(
    request: Request,
    payload: StudioImageGenerateRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Generate an AI illustration for Studio articles."""
    asset_base = (
        str(request.url_for("list_article_images", article_id=payload.article_id))
        if payload.article_id else ""
    )
    return ok(await service.generate_studio_image(db, payload, asset_base=asset_base))
