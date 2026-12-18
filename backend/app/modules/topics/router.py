"""FastAPI router for Module 2: Topics (今日可写清单)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Body, Depends, Query
from sqlalchemy.orm import Session

from app.core.database import get_db
from app.core.responses import ok
from app.modules.sources.report_cache import SyncSession
from app.modules.topics import service
from app.modules.topics.schemas import (
    ManualTopicCreate,
    TopicClusterRequest,
    TopicMergeRequest,
    TopicStrategyUpdate,
    TopicUpdate,
)

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_topics(
    db: DbSession,
    status: Annotated[str | None, Query()] = None,
    date: Annotated[str | None, Query()] = None,
    sort_by: Annotated[str | None, Query()] = None,
    include_content: Annotated[bool, Query()] = True,
    lite: Annotated[bool, Query()] = False,
) -> dict[str, Any]:
    """List daily topic briefings ordered by heat or multi-dimensional recommendation lens."""
    return ok(
        service.list_topics(
            db,
            status=status,
            briefing_date=date,
            sort_by=sort_by,
            include_content=include_content,
            lite=lite,
        )
    )


@router.post("/cluster")
async def cluster_topics(
    db: SyncSession,
    payload: TopicClusterRequest | None = Body(default=None),  # noqa: B008
) -> dict[str, Any]:
    """Select AIHOT ranks 1–4, optionally synchronizing the ranking first."""
    return ok(await service.ranked_topics(db, refresh=bool(payload and payload.refresh)))


@router.post("/manual")
def create_manual_topic(
    payload: ManualTopicCreate,
    db: DbSession,
) -> dict[str, Any]:
    """Jump-queue manual topic creation bypassing RSS clustering."""
    return ok(service.create_manual_topic(db, payload))


@router.post("/merge")
def merge_topics(
    payload: TopicMergeRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Merge source topic materials into target topic and ignore source."""
    return ok(service.merge_topics(db, payload))


@router.get("/strategy")
def get_screening_strategy(db: DbSession) -> dict[str, Any]:
    return ok(service.get_screening_strategy(db))


@router.put("/strategy")
def update_screening_strategy(payload: TopicStrategyUpdate, db: DbSession) -> dict[str, Any]:
    return ok(service.update_screening_strategy(db, payload))


@router.get("/{topic_id}")
def get_topic(
    topic_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Retrieve a single topic briefing with linked materials."""
    return ok(service.get_topic(db, topic_id))


@router.patch("/{topic_id}")
def update_topic(
    topic_id: int,
    payload: TopicUpdate,
    db: DbSession,
) -> dict[str, Any]:
    """Light-edit topic fields or transition status."""
    return ok(service.update_topic(db, topic_id, payload))
