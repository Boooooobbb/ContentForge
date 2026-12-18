"""FastAPI router for Module 5: Articles (稿件堆)."""

from __future__ import annotations

from typing import Annotated, Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core import article_snapshots
from app.core.database import get_db
from app.core.models import Article
from app.core.responses import ok
from app.modules.articles import service
from app.modules.articles.schemas import ArticlePublishRequest

router = APIRouter()
DbSession = Annotated[Session, Depends(get_db)]


@router.get("")
def list_articles(
    db: DbSession,
    status: Annotated[str | None, Query()] = None,
    template_id: Annotated[int | None, Query()] = None,
    include_content: Annotated[bool, Query()] = True,
    limit: Annotated[int | None, Query(ge=1, le=200)] = None,
) -> dict[str, Any]:
    """List articles with status/template filters and lightweight progress metadata."""
    return ok(
        service.list_articles(
            db,
            status=status,
            template_id=template_id,
            include_content=include_content,
            limit=limit,
        )
    )


@router.get("/{article_id}/final")
def inspect_final(article_id: int, db: DbSession) -> dict[str, Any]:
    article = db.get(Article, article_id)
    if article is None:
        raise HTTPException(404, "稿件不存在")
    return ok(article_snapshots.inspect_final(db, article))


@router.get("/{article_id:int}")
def get_article(
    article_id: int,
    db: DbSession,
) -> dict[str, Any]:
    """Retrieve a single enriched article by ID."""
    return ok(service.get_article(db, article_id))


@router.delete("/{article_id:int}")
def delete_article(
    article_id: int,
    db: DbSession,
    expected_updated_at: Annotated[str, Query(min_length=1)],
) -> dict[str, Any]:
    return ok(service.delete_article(db, article_id, expected_updated_at))


@router.patch("/{article_id}/publish")
def publish_article(
    article_id: int,
    payload: ArticlePublishRequest,
    db: DbSession,
) -> dict[str, Any]:
    """Backfill official WeChat publish link and lightweight self-review rating/note."""
    return ok(service.publish_and_review_article(db, article_id, payload))
