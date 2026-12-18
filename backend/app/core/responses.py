"""Unified API response envelope and canonical domain string enums."""

from __future__ import annotations

from enum import Enum
from typing import Any


def ok(data: Any, message: str = "ok") -> dict[str, Any]:
    """Build a uniform success response payload."""
    return {"code": 0, "message": message, "data": data}


class SourceType(str, Enum):
    RSS = "rss"
    MANUAL = "manual"


class TopicStatus(str, Enum):
    PENDING = "pending"
    SELECTED = "selected"
    STARRED = "starred"
    IGNORED = "ignored"
    DRAFTED = "drafted"


class TemplateCategory(str, Enum):
    QUICK_COMMENT = "quick_comment"
    DEEP_DIVE = "deep_dive"
    TOOL_REVIEW = "tool_review"
    OPINION_CLASH = "opinion_clash"


class TemplateStatus(str, Enum):
    DRAFT_PENDING = "draft_pending"
    ACTIVE = "active"
    DISABLED = "disabled"


class ArticleStatus(str, Enum):
    DRAFT = "draft"
    PUBLISHED = "published"

    @classmethod
    def from_storage(cls, value: str) -> str:
        """Group legacy unpublished states under drafts without rewriting saved articles."""
        return cls.PUBLISHED.value if value == cls.PUBLISHED.value else cls.DRAFT.value


class SelfRating(str, Enum):
    GOOD = "good"
    AVERAGE = "average"
    POOR = "poor"
