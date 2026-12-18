"""Store confirmed publications and compare them with the selected original draft."""

from __future__ import annotations

from collections import Counter

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.core.models import Article, DraftSnapshot, FinalSnapshot, RuntimeKV
from app.modules.articles.schemas import ArticlePublishRequest


def _original(variant: dict) -> dict:
    return {k: variant[k] for k in ("title", "content_markdown", "outline", "label")}


def save_draft(db: Session, article: Article, variants: list[dict]) -> None:
    db.add(
        DraftSnapshot(
            article_id=article.id, generation=article.generation_count, scope="",
            originals={v["id"]: _original(v) for v in variants},
        )
    )


def append_variant(db: Session, article: Article, variant: dict) -> None:
    draft = db.get(DraftSnapshot, (article.id, article.generation_count), populate_existing=True)
    if draft and variant["id"] not in draft.originals:
        draft.originals = {**draft.originals, variant["id"]: _original(variant)}


def _changes(original: dict, title: str, body: str) -> dict:
    initial = original["content_markdown"]
    # Compare paragraph multisets in linear time, including pasted long posts.
    old_lines, new_lines = (
        Counter(line.strip() for line in copy.splitlines() if line.strip())
        for copy in (initial, body)
    )
    return {
        "removed_lines": sum((old_lines - new_lines).values()),
        "added_lines": sum((new_lines - old_lines).values()),
        "title_changed": original["title"] != title,
        "before_length": len(initial),
        "after_length": len(body),
        "body_changed": initial.strip() != body.strip(),
    }


def save_final(db: Session, article: Article, payload: ArticlePublishRequest) -> None:
    current = db.get(FinalSnapshot, article.id)
    # A rating or note alone must never overwrite the confirmed copy.
    if current and not (payload.use_workspace or payload.final_body is not None):
        return
    if payload.final_body == "" or payload.final_title == "":
        raise HTTPException(422, "请填写完整的终稿内容")
    state = db.get(RuntimeKV, f"studio_variants:{article.id}")
    variant = (state.value.get("selected_variant_id") if state else None) or ""
    draft = db.get(DraftSnapshot, (article.id, article.generation_count))
    original = draft.originals.get(variant) if draft else None
    final = current or FinalSnapshot(article_id=article.id)
    final.generation = article.generation_count
    final.variant = variant
    final.scope = ""
    final.title = payload.final_title or article.title
    final.body = payload.final_body or article.content_markdown
    final.external = payload.final_body is not None
    final.changes = _changes(original, final.title, final.body) if original else {}
    # Older databases still have these columns. Do not carry legacy preferences into a new copy.
    final.profile = None
    final.signals = []
    db.add(final)


def _final_data(final: FinalSnapshot) -> dict:
    return {
        "generation": final.generation,
        "variant": final.variant,
        "title": final.title,
        "body": final.body,
        "external": final.external,
        "changes": final.changes,
    }


def inspect_final(db: Session, article: Article) -> dict:
    final = db.get(FinalSnapshot, article.id)
    previous = db.get(DraftSnapshot, (article.id, final.generation)) if final else None
    original = previous.originals.get(final.variant) if previous and final else None
    return {
        "original": original,
        "updated_at": article.updated_at.isoformat(),
        "final": _final_data(final) if final else None,
    }
