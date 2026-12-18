"""Daily material retention. Call with a fresh session before serving requests."""

import hashlib
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.core.models import (
    Article,
    DraftSnapshot,
    FinalSnapshot,
    Material,
    RuntimeKV,
    TopicMaterialLink,
    pool_start,
    today_str,
)

MARKER = "materials:daily_cleanup"


def feed_key(url: str, title: str) -> str:
    return hashlib.sha256((url.strip() or title.strip()).encode()).hexdigest()


def _references(data: Any, ids: set[int], urls: set[str]) -> None:
    if isinstance(data, list):
        for item in data:
            _references(item, ids, urls)
    elif isinstance(data, dict):
        for key, value in data.items():
            if key in ("material_id", "material_ids"):
                for mid in value if isinstance(value, list) else [value]:
                    if str(mid).isdecimal():
                        ids.add(int(mid))
            elif key == "url" and isinstance(value, str) and value.strip():
                urls.add(value.strip())
            elif isinstance(value, (dict, list)):
                _references(value, ids, urls)


def clean_materials(db: Session, now: datetime) -> int:
    """Commit the date marker and deletion atomically, once per Beijing day."""
    from app.core.team_auth import expire_sessions
    from app.modules.studio.article_assets import clean_unused

    day = today_str(now)
    with db.begin():
        dialect = db.get_bind().dialect.name
        if dialect == "postgresql":
            db.execute(text("SELECT pg_advisory_xact_lock(721004918)"))
        elif dialect == "sqlite":
            db.execute(text("BEGIN IMMEDIATE"))
        marker = db.get(RuntimeKV, MARKER)
        if marker and marker.value.get("day", "") >= day and "images_deleted" in marker.value:
            return 0

        if dialect == "postgresql":
            # Prevent concurrent edits to citations and links during the reference scan.
            db.execute(
                text(
                    "LOCK TABLE topic_material_links, articles, draft_snapshots, "
                    "final_snapshots, article_images, runtime_kv IN SHARE ROW EXCLUSIVE MODE"
                )
            )
        images_deleted = clean_unused(db, now)
        expire_sessions(db, now)
        db.execute(delete(RuntimeKV).where(
            (RuntimeKV.key.startswith("aihot:timeline:") | RuntimeKV.key.startswith("aihot:brief:")
             | RuntimeKV.key.startswith("aihot:thumb:")),
            RuntimeKV.updated_at < now - timedelta(days=1)
        ))
        if marker and marker.value.get("day", "") >= day:
            marker.value = {**marker.value, "images_deleted": images_deleted}
            return 0
        ids: set[int] = set()
        urls: set[str] = set()
        for query in (
            select(Article.citations),
            select(DraftSnapshot.originals, DraftSnapshot.ai_edits),
            select(FinalSnapshot.changes),
            select(RuntimeKV.value).where(RuntimeKV.key.startswith("studio_")),
        ):
            for row in db.execute(query):
                for payload in row:
                    _references(payload, ids, urls)

        expired = (
            Material.fetched_at < pool_start(now),
            ~select(TopicMaterialLink.id)
            .where(TopicMaterialLink.material_id == Material.id)
            .exists(),
        )
        candidates = db.execute(
            select(Material.id, Material.url, Material.title, Material.is_manual)
            .where(*expired)
            .order_by(Material.id)
        )
        # Only bounded fingerprints survive deletion, so undated RSS items cannot
        # immediately refill the pool on the next fetch.
        fingerprints = list(marker.value.get("recent", [])) if marker else []
        removable = []
        for mid, url, title, manual in candidates:
            if mid not in ids and url.strip() not in urls:
                removable.append(mid)
                if not manual:
                    fingerprints.append(feed_key(url, title))
        deleted = 0
        for i in range(0, len(removable), 500):
            result = db.execute(
                delete(Material)
                .where(*expired, Material.id.in_(removable[i : i + 500]))
                .execution_options(synchronize_session=False)
            )
            deleted += result.rowcount
        if marker is None:
            marker = RuntimeKV(key=MARKER)
            db.add(marker)
        marker.value = {"day": day, "deleted": deleted, "recent": fingerprints[-4096:],
                        "images_deleted": images_deleted}
        marker.updated_at = now
        return deleted
