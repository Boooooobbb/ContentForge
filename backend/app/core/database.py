"""SQLAlchemy 2.0 database engine, session factory, and base declarative class."""

from __future__ import annotations

import threading
import time
from collections.abc import Generator
from pathlib import Path
from typing import Any

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DisconnectionError, IntegrityError
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.core.config import settings


class Base(DeclarativeBase):
    """Canonical SQLAlchemy 2.0 declarative base for all ContentForge models."""


def _ensure_sqlite_parent_dir(database_url: str) -> None:
    url = make_url(database_url)
    if url.drivername.startswith("sqlite") and url.database and url.database != ":memory:":
        db_path = Path(url.database)
        db_path.parent.mkdir(parents=True, exist_ok=True)


_ensure_sqlite_parent_dir(settings.DATABASE_URL)

_is_sqlite = settings.DATABASE_URL.startswith("sqlite")
_IDLE_PRE_PING_SECONDS = 30.0
_engine_kwargs: dict[str, Any] = {"future": True}
if _is_sqlite:
    _engine_kwargs["connect_args"] = {"check_same_thread": False}
else:
    _engine_kwargs.update(
        {
            "pool_recycle": 300,
            "pool_size": 5,
            "max_overflow": 10,
        }
    )

engine = create_engine(
    settings.DATABASE_URL,
    **_engine_kwargs,
)

if _is_sqlite:

    @event.listens_for(engine, "connect")
    def _set_sqlite_pragma(dbapi_connection: Any, _connection_record: Any) -> None:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
else:

    @event.listens_for(engine, "checkin")
    def _record_pool_checkin(_dbapi_connection: Any, connection_record: Any) -> None:
        connection_record.info["last_checkin"] = time.monotonic()

    @event.listens_for(engine, "checkout")
    def _ping_idle_connection(
        dbapi_connection: Any, connection_record: Any, _connection_proxy: Any
    ) -> None:
        # Only probe idle connections after >30s so active requests skip extra SELECT 1 RTTs.
        last_checkin = connection_record.info.get("last_checkin")
        if last_checkin is None or (time.monotonic() - last_checkin) <= _IDLE_PRE_PING_SECONDS:
            return
        try:
            cursor = dbapi_connection.cursor()
            cursor.execute("SELECT 1")
            cursor.close()
        except Exception as exc:
            raise DisconnectionError("stale pooled connection") from exc


SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

_init_lock = threading.Lock()
_initialized = False


def init_db() -> None:
    """Import canonical ORM models and create missing database tables."""
    import app.core.models  # noqa: F401

    Base.metadata.create_all(bind=engine)


def _clear_confirmed_article_batch() -> None:
    """One production data migration for the verified batch, never future drafts."""
    import hashlib
    import json
    import os

    from sqlalchemy import delete, select

    from app.core.models import Article, DraftSnapshot, FinalSnapshot, RuntimeKV

    if os.getenv("VERCEL_ENV") != "production" or engine.dialect.name != "postgresql":
        return

    with SessionLocal.begin() as db:
        ids = list(range(1, 28))
        rows = db.execute(
            select(Article.id, Article.created_at, Article.updated_at)
            .where(Article.id.in_(ids))
            .order_by(Article.id)
            .with_for_update()
        )
        batch = [(i, created.isoformat(), updated.isoformat()) for i, created, updated in rows]
        digest = hashlib.sha256(json.dumps(batch).encode()).hexdigest()
        if digest != "da8301eea6c99a90640e40e89fd5b222d25d31fb9d0111948e4177056e427d6c":
            return

        keys = [f"studio_{kind}:{i}" for i in ids for kind in ("variants", "images", "annotations")]
        db.execute(delete(RuntimeKV).where(RuntimeKV.key.in_(keys)))
        for model in (DraftSnapshot, FinalSnapshot):
            db.execute(delete(model).where(model.article_id.in_(ids)))
        deleted = db.execute(delete(Article).where(Article.id.in_(ids)))
        if deleted.rowcount != len(ids):
            raise RuntimeError("Unexpected number of articles, rolling back")


def ensure_initialized() -> None:
    """Idempotently initialize schema and initial seed data once per process."""
    global _initialized
    if _initialized:
        return
    with _init_lock:
        if _initialized:
            return
        init_db()
        from app.core.seed import (
            ensure_aihot_ranking,
            ensure_builtin_preset_templates,
            ensure_builtin_sources,
        )

        with SessionLocal() as db:
            try:
                ensure_builtin_sources(db)
                ensure_aihot_ranking(db)
                ensure_builtin_preset_templates(db)
            except IntegrityError:
                db.rollback()
        _clear_confirmed_article_batch()
        _initialized = True


_last_cleanup_day = ""


def get_db() -> Generator[Session, None, None]:
    """FastAPI dependency yielding a transactional SQLAlchemy Session."""
    if not _initialized:
        ensure_initialized()
    from app.core.material_retention import clean_materials
    from app.core.models import today_str, utcnow

    global _last_cleanup_day
    db = SessionLocal()
    try:
        now = utcnow()
        if _last_cleanup_day != today_str(now):
            clean_materials(db, now)
            _last_cleanup_day = today_str(now)
        yield db
    finally:
        db.close()
