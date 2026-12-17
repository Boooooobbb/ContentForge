"""Canonical SQLAlchemy 2.0 ORM models for ContentForge (6 core tables)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def utcnow() -> datetime:
    """Return timezone-aware current UTC datetime."""
    return datetime.now(UTC)


BEIJING = timezone(timedelta(hours=8))


def today_str(now: datetime | None = None) -> str:
    return (now or utcnow()).astimezone(BEIJING).date().isoformat()


def pool_start(now: datetime | None = None) -> datetime:
    """Beijing midnight as an aware UTC timestamp, including for SQLite comparisons."""
    local = (now or utcnow()).astimezone(BEIJING)
    return local.replace(hour=0, minute=0, second=0, microsecond=0).astimezone(UTC)


class Source(Base):
    """Module 1: Information source subscription (RSS priority + manual channel)."""

    __tablename__ = "sources"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False, default="rss")
    url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    fetch_interval_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=360)
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    ip_topic: Mapped[str] = mapped_column(String(120), nullable=False, default="AI 提效实战派")
    weight: Mapped[int] = mapped_column(Integer, nullable=False, default=5)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    last_fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class Material(Base):
    """Module 1: Deduplicated raw material pool ingested from RSS or manual entry."""

    __tablename__ = "materials"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_id: Mapped[int | None] = mapped_column(
        ForeignKey("sources.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    content: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_name: Mapped[str] = mapped_column(String(200), nullable=False, default="手动录入")
    tags: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    fetched_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    url_hash: Mapped[str] = mapped_column(String(64), nullable=False, default="", index=True)
    title_fingerprint: Mapped[str] = mapped_column(
        String(500), nullable=False, default="", index=True
    )
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class ReportImages(Base):
    """Original image links from the most recent AIHOT report selection."""

    __tablename__ = "aihot_report_images"

    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), primary_key=True
    )
    report_url: Mapped[str] = mapped_column(String(1000))
    images: Mapped[dict[str, str | dict[str, str]]] = mapped_column(JSON)


class HotRank(Base):
    """Current AIHOT snapshot, independent of the original material source."""

    __tablename__ = "aihot_ranks"

    source_id: Mapped[int] = mapped_column(ForeignKey("sources.id", ondelete="CASCADE"), primary_key=True)
    rank: Mapped[int] = mapped_column(Integer, primary_key=True)
    material_id: Mapped[int] = mapped_column(ForeignKey("materials.id", ondelete="CASCADE"), index=True)
    source_count: Mapped[int] = mapped_column(Integer)
    latest: Mapped[str] = mapped_column(String(32))
    synced_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Template(Base):
    """Module 3: Reusable structural skeleton + IP-bound style constraints."""

    __tablename__ = "templates"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(
        String(32), nullable=False, default="quick_comment", index=True
    )
    target_ip: Mapped[str] = mapped_column(String(120), nullable=False, default="AI 提效实战派")
    status: Mapped[str] = mapped_column(
        String(32), nullable=False, default="draft_pending", index=True
    )
    title_formulas: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    opening_hook: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    argument_slots: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    case_citation_rules: Mapped[str] = mapped_column(Text, nullable=False, default="")
    ending_action: Mapped[str] = mapped_column(Text, nullable=False, default="")
    tone_style: Mapped[str] = mapped_column(Text, nullable=False, default="")
    forbidden_words: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    case_preferences: Mapped[str] = mapped_column(Text, nullable=False, default="")
    extraction_rationale: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_article_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class TopicBriefing(Base):
    """Module 2: Daily clustered writable topic briefing card."""

    __tablename__ = "topic_briefings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    one_line_summary: Mapped[str] = mapped_column(Text, nullable=False, default="")
    why_worth_writing: Mapped[str] = mapped_column(Text, nullable=False, default="")
    source_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    heat_score: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    timeliness_score: Mapped[int] = mapped_column(Integer, nullable=False, default=80)
    relevance_score: Mapped[int] = mapped_column(Integer, nullable=False, default=75)
    recommended_template_id: Mapped[int | None] = mapped_column(
        ForeignKey("templates.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending", index=True)
    is_manual: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    merged_from_ids: Mapped[list[int]] = mapped_column(JSON, nullable=False, default=list)
    briefing_date: Mapped[str] = mapped_column(
        String(10), nullable=False, default=today_str, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class TopicMaterialLink(Base):
    """Many-to-many join table linking TopicBriefing cards to traceable raw Materials."""

    __tablename__ = "topic_material_links"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic_id: Mapped[int] = mapped_column(
        ForeignKey("topic_briefings.id", ondelete="CASCADE"), nullable=False, index=True
    )
    material_id: Mapped[int] = mapped_column(
        ForeignKey("materials.id", ondelete="CASCADE"), nullable=False, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )


class Article(Base):
    """Modules 4 & 5: Generated article draft, refined content, publish proof, and review."""

    __tablename__ = "articles"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    topic_id: Mapped[int | None] = mapped_column(
        ForeignKey("topic_briefings.id", ondelete="SET NULL"), nullable=True, index=True
    )
    template_id: Mapped[int | None] = mapped_column(
        ForeignKey("templates.id", ondelete="SET NULL"), nullable=True, index=True
    )
    title: Mapped[str] = mapped_column(String(300), nullable=False)
    title_options: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    outline: Mapped[list[str]] = mapped_column(JSON, nullable=False, default=list)
    content_markdown: Mapped[str] = mapped_column(Text, nullable=False, default="")
    citations: Mapped[list[dict[str, Any]]] = mapped_column(JSON, nullable=False, default=list)
    personal_viewpoint: Mapped[str] = mapped_column(Text, nullable=False, default="")
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="draft", index=True)
    publish_url: Mapped[str] = mapped_column(String(1000), nullable=False, default="")
    self_rating: Mapped[str | None] = mapped_column(String(16), nullable=True)
    review_note: Mapped[str] = mapped_column(Text, nullable=False, default="")
    generation_count: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )


class ArticleImage(Base):
    """One permanent copy of an inserted original across all versions of an article."""

    __tablename__ = "article_images"

    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True)
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    mime: Mapped[str] = mapped_column(String(32))
    data: Mapped[bytes] = mapped_column(LargeBinary)


class DraftSnapshot(Base):
    """Original variants are never rewritten by editing or variant selection."""

    __tablename__ = "draft_snapshots"

    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer, primary_key=True)
    originals: Mapped[dict[str, Any]] = mapped_column(JSON)
    ai_edits: Mapped[list[dict[str, str]]] = mapped_column(JSON, default=list)
    scope: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class FinalSnapshot(Base):
    """One confirmed publication per article, independent of the editable copy."""

    __tablename__ = "final_snapshots"

    article_id: Mapped[int] = mapped_column(ForeignKey("articles.id", ondelete="CASCADE"), primary_key=True)
    generation: Mapped[int] = mapped_column(Integer)
    variant: Mapped[str] = mapped_column(String(64))
    title: Mapped[str] = mapped_column(String(300))
    body: Mapped[str] = mapped_column(Text)
    external: Mapped[bool] = mapped_column(Boolean)
    scope: Mapped[str] = mapped_column(Text)
    profile: Mapped[str | None] = mapped_column(String(36), index=True)
    signals: Mapped[list[str]] = mapped_column(JSON, default=list)
    changes: Mapped[dict[str, Any]] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


class RuntimeKV(Base):
    """Lightweight durable JSON key-value store for cloud/serverless module state."""

    __tablename__ = "runtime_kv"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value: Mapped[dict[str, Any]] = mapped_column(JSON, nullable=False, default=dict)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow
    )
