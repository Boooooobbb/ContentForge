"""Pydantic schemas for Module 4: Studio (成稿工作台)."""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.responses import ArticleStatus


class WritingOptions(BaseModel):
    memory_id: str | None = Field(None, pattern=r"^[a-f0-9]{32}$")
    report_image_ids: list[Annotated[str, Field(pattern=r"^[a-f0-9]{64}$")]] = Field(
        default_factory=list, max_length=12
    )


class ImageRecommendationRequest(BaseModel):
    title: str = Field("", max_length=500)
    personal_viewpoint: str = Field("", max_length=1000)
    outline: str = Field("", max_length=1500)
    selected_keys: list[Annotated[str, Field(pattern=r"^[\w-]{1,100}$")]] = Field(
        default_factory=list, max_length=50
    )


class StudioGenerateRequest(WritingOptions):
    """Generate a traceable first draft from topic + materials + active template."""

    topic_id: int = Field(..., ge=1)
    material_ids: list[int] = Field(default_factory=list)
    template_id: int = Field(..., ge=1)
    personal_viewpoint: str = Field(default="", max_length=1000)
    variant_count: int = Field(default=3, ge=1, le=3)
    length_preset: Literal["concise", "standard", "deep"] = "standard"
    style_preset: Literal["balanced", "conversational", "sharp", "pragmatic"] = "balanced"

    @field_validator("personal_viewpoint")
    @classmethod
    def clean_viewpoint(cls, v: str) -> str:
        return v.strip()


class StudioRegenerateRequest(WritingOptions):
    """Micro-loop regeneration (switch template / refine viewpoint or instruction)."""

    template_id: int | None = Field(default=None, ge=1)
    personal_viewpoint: str | None = Field(default=None, max_length=1000)
    instruction: str | None = Field(default=None, max_length=1000)
    material_ids: list[int] | None = Field(default=None)
    variant_count: int = Field(default=3, ge=1, le=3)
    length_preset: Literal["concise", "standard", "deep"] = "standard"
    style_preset: Literal["balanced", "conversational", "sharp", "pragmatic"] = "balanced"

    @field_validator("personal_viewpoint", "instruction")
    @classmethod
    def clean_optional_text(cls, v: str | None) -> str | None:
        return v.strip() if v is not None else None


class ArchiveImageRequest(BaseModel):
    url: str = Field(min_length=1, max_length=4096)
    report_key: str | None = Field(None, pattern=r"^[a-zA-Z0-9_-]{1,100}$")


class StudioArticleSaveRequest(BaseModel):
    """Save manual refinements and status transitions in the Studio editor."""

    expected_updated_at: datetime | None = Field(default=None, exclude=True)
    title: str | None = Field(default=None, min_length=1, max_length=300)
    title_options: list[str] | None = None
    outline: list[str] | None = None
    content_markdown: str | None = None
    status: ArticleStatus | None = None
    personal_viewpoint: str | None = Field(default=None, max_length=1000)

    @field_validator("title")
    @classmethod
    def validate_title(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("稿件标题不能为空")
        return cleaned


class StudioSelectVariantRequest(BaseModel):
    expected_updated_at: datetime | None = None
    variant_id: str = Field(min_length=1, max_length=64)
    current_title: str | None = None
    current_title_options: list[str] | None = None
    current_outline: list[str] | None = None
    current_content_markdown: str | None = None


class StudioAnnotationCreateRequest(BaseModel):
    selected_text: str = Field(min_length=1, max_length=4000)
    start_offset: int = Field(ge=0)
    end_offset: int = Field(gt=0)
    comment: str = Field(min_length=1, max_length=1000)
    variant_id: str | None = Field(default=None, max_length=64)

    @model_validator(mode="after")
    def validate_selection(self) -> Self:
        if self.end_offset <= self.start_offset:
            raise ValueError("标注结束位置必须大于开始位置")
        if not self.selected_text.strip() or not self.comment.strip():
            raise ValueError("选中文本和标注意见不能为空")
        return self


class StudioAnnotationApplyRequest(BaseModel):
    content_markdown: str | None = None
    comment: str | None = Field(default=None, max_length=1000)


class StudioAnnotationApplyAllRequest(BaseModel):
    content_markdown: str | None = None
    variant_id: str | None = Field(default=None, max_length=64)


class StudioImageGenerateRequest(BaseModel):
    """Generate a cover or inline illustration for an article."""

    article_id: int | None = Field(default=None, ge=1)
    prompt: str = Field(..., min_length=2, max_length=1200)
    style: str = Field(default="editorial_minimal", max_length=64)
    aspect_ratio: str = Field(default="16:9", max_length=32)
    usage: str = Field(default="inline", max_length=32)
    alt_text: str = Field(default="", max_length=120)
    cover_icon_id: str | None = Field(default=None, pattern=r"^(skydive|[1-9][0-9]{4,11})$")

    @field_validator("prompt", "style", "aspect_ratio", "usage", "alt_text")
    @classmethod
    def strip_image_fields(cls, v: str) -> str:
        return v.strip()
