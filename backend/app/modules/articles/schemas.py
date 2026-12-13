"""Pydantic schemas for Module 5: Articles (稿件与复盘列表)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator

from app.core.responses import ArticleStatus, SelfRating


class WeeklyTargetUpdate(BaseModel):
    """User-configurable weekly publishing target payload."""

    weekly_target: int = Field(..., ge=1, le=50, description="每周目标发布篇数（1-50）")

    @field_validator("weekly_target", mode="before")
    @classmethod
    def reject_boolean_target(cls, v: object) -> object:
        if isinstance(v, bool):
            # Pydantic @field_validator converts ValueError into ValidationError (422), not TypeError.
            raise ValueError("每周目标必须为 1 至 50 之间的整数")  # noqa: TRY004
        return v


class ArticlePublishRequest(BaseModel):
    """Publish proof backfill & lightweight self-review payload."""

    memory_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    learn_style: bool | None = None
    final_title: str | None = Field(None, max_length=300)
    final_body: str | None = Field(None, max_length=200000)
    use_workspace: bool = False
    expected_updated_at: str | None = None
    status: ArticleStatus | None = None
    publish_url: str | None = Field(default=None, max_length=1000)
    self_rating: SelfRating | None = None
    review_note: str | None = Field(default=None, max_length=1000)

    @field_validator("publish_url", "review_note", "final_title", "final_body")
    @classmethod
    def strip_optional_text(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None
