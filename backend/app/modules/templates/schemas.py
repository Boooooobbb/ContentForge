"""Pydantic schemas for Module 3: Templates (模板库)."""

from __future__ import annotations

from pydantic import BaseModel, Field, field_validator, model_validator

from app.core.config import settings
from app.core.responses import TemplateCategory, TemplateStatus


class OpeningHookSchema(BaseModel):
    hook_type: str = Field(default="痛点反问型", max_length=120)
    writing_instruction: str = Field(default="")
    suggested_words: int = Field(default=120, ge=20, le=800)


class ArgumentSlotSchema(BaseModel):
    slot_name: str = Field(..., min_length=1, max_length=150)
    progression_logic: str = Field(default="")
    writing_guidance: str = Field(default="")


class TemplateCreate(BaseModel):
    """Create a template (manually or after 骨皮分离 calibration)."""

    name: str = Field(..., min_length=1, max_length=200)
    category: TemplateCategory
    target_ip: str = Field(
        default_factory=lambda: settings.DEFAULT_IP_NAME,
        max_length=120,
    )
    status: TemplateStatus = Field(default=TemplateStatus.DRAFT_PENDING)
    title_formulas: list[str] = Field(default_factory=list)
    opening_hook: OpeningHookSchema = Field(default_factory=OpeningHookSchema)
    argument_slots: list[ArgumentSlotSchema] = Field(default_factory=list)
    case_citation_rules: str = Field(default="")
    ending_action: str = Field(default="")
    tone_style: str = Field(default="")
    forbidden_words: list[str] = Field(default_factory=list)
    case_preferences: str = Field(default="")
    extraction_rationale: str = Field(default="")
    source_article_id: int | None = Field(default=None)

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("模板名称不能为空")
        return cleaned

    @field_validator("title_formulas", "forbidden_words")
    @classmethod
    def clean_str_list(cls, v: list[str]) -> list[str]:
        return [item.strip() for item in v if item and item.strip()]


class TemplateUpdate(BaseModel):
    """Update full template skeleton & style constraints."""

    name: str | None = Field(default=None, min_length=1, max_length=200)
    category: TemplateCategory | None = None
    target_ip: str | None = Field(default=None, max_length=120)
    status: TemplateStatus | None = None
    title_formulas: list[str] | None = None
    opening_hook: OpeningHookSchema | None = None
    argument_slots: list[ArgumentSlotSchema] | None = None
    case_citation_rules: str | None = None
    ending_action: str | None = None
    tone_style: str | None = None
    forbidden_words: list[str] | None = None
    case_preferences: str | None = None
    extraction_rationale: str | None = None
    source_article_id: int | None = None

    @field_validator("name")
    @classmethod
    def validate_name(cls, v: str | None) -> str | None:
        if v is None:
            return None
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("模板名称不能为空")
        return cleaned

    @field_validator("title_formulas", "forbidden_words")
    @classmethod
    def clean_str_list(cls, v: list[str] | None) -> list[str] | None:
        if v is None:
            return None
        return [item.strip() for item in v if item and item.strip()]


class TemplateStatusUpdate(BaseModel):
    status: TemplateStatus


class TemplateExtractRequest(BaseModel):
    """Reverse-extract structural skeleton from 1-3 benchmark articles."""

    category: TemplateCategory
    sample_articles: list[str] = Field(..., min_length=1, max_length=3)
    highlight_note: str = Field(default="", max_length=500)
    source_article_id: int | None = Field(default=None)

    @field_validator("sample_articles")
    @classmethod
    def clean_samples(cls, v: list[str]) -> list[str]:
        cleaned = [text.strip() for text in v if text and text.strip()]
        if not cleaned:
            raise ValueError("请至少粘贴 1 篇非空的标杆爆文正文")
        if len(cleaned) > 3:
            raise ValueError("单次最多支持粘贴 3 篇同类型标杆爆文")
        return cleaned

    @field_validator("highlight_note")
    @classmethod
    def clean_note(cls, v: str) -> str:
        return v.strip()


class TemplateFetchUrlRequest(BaseModel):
    """Fetch and parse article structure from a URL (WeChat or web)."""

    url: str = Field(..., min_length=1, max_length=2000)

    @field_validator("url")
    @classmethod
    def clean_url(cls, v: str) -> str:
        cleaned = v.strip()
        if not cleaned:
            raise ValueError("请输入公众号或文章链接")
        return cleaned


class TemplateDeconstructRequest(BaseModel):
    """Deconstruct an article URL (or manual fallback text) into a 4-genre template skeleton."""

    url: str = Field(default="", max_length=2000)
    manual_title: str = Field(default="", max_length=300)
    manual_content: str = Field(default="", max_length=80000)
    category_override: TemplateCategory | None = Field(default=None)
    highlight_note: str = Field(default="", max_length=500)
    source_article_id: int | None = Field(default=None)

    @field_validator("url", "manual_title", "manual_content", "highlight_note")
    @classmethod
    def strip_text(cls, v: str) -> str:
        return v.strip()

    @model_validator(mode="after")
    def require_url_or_manual_content(self) -> TemplateDeconstructRequest:
        if not self.url and not self.manual_content:
            raise ValueError("请粘贴公众号 / 文章链接，或粘贴原文内容")
        return self


class TrialPreviewRequest(BaseModel):
    """Run a quick trial preview on a historical topic before enabling."""

    topic_id: int = Field(..., ge=1)
