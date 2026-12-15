"""Thread-safe JSON persistence for Module 1 scheduler config, source health, and fetch history."""

from __future__ import annotations

import copy
import json
import logging
import os
import tempfile
import threading
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.database import SessionLocal, ensure_initialized
from app.core.models import RuntimeKV

logger = logging.getLogger(__name__)

MAX_FETCH_HISTORY = 30
_DEFAULT_STATE_PATH = Path(__file__).resolve().parents[3] / "data" / "sources_state.json"
_VERCEL_TMP_STATE_PATH = Path("/tmp/contentforge_sources_state.json")
_RUNTIME_KV_KEY = "sources_state"
_DB_CACHE_TTL_SECONDS = 5.0

_LOCK = threading.RLock()
_DB_STATE_CACHE: dict[str, Any] | None = None
_DB_STATE_CACHE_TS: float = 0.0


def clear_cache() -> None:
    """Clear the short-lived in-process DB state cache."""
    global _DB_STATE_CACHE, _DB_STATE_CACHE_TS
    with _LOCK:
        _DB_STATE_CACHE = None
        _DB_STATE_CACHE_TS = 0.0


def _utcnow() -> datetime:
    return datetime.now(UTC)


def _utcnow_iso() -> str:
    return _utcnow().isoformat()


def get_state_file_path() -> Path:
    """Resolve state file path dynamically (supports SOURCES_STATE_FILE override in tests)."""
    env_override = (os.getenv("SOURCES_STATE_FILE") or "").strip()
    if env_override:
        return Path(env_override)
    if (os.getenv("VERCEL") or "").strip():
        return _VERCEL_TMP_STATE_PATH
    return _DEFAULT_STATE_PATH


def _use_db_store() -> bool:
    """Use Postgres RuntimeKV when running against non-SQLite DB without explicit file override."""
    if (os.getenv("SOURCES_STATE_FILE") or "").strip():
        return False
    return not settings.DATABASE_URL.startswith("sqlite")


def _default_state() -> dict[str, Any]:
    return {
        "scheduler": {
            "enabled": False,
            "tick_seconds": 300,
            "last_run_at": None,
            "last_run_summary": None,
        },
        "source_health": {},
        "fetch_history": [],
    }


def _normalize_state(raw: Any) -> dict[str, Any]:
    state = _default_state()
    if not isinstance(raw, dict):
        return state

    raw_sched = raw.get("scheduler")
    if isinstance(raw_sched, dict):
        state["scheduler"]["enabled"] = bool(raw_sched.get("enabled", False))
        try:
            tick = int(raw_sched.get("tick_seconds", 300))
        except (TypeError, ValueError):
            tick = 300
        state["scheduler"]["tick_seconds"] = max(60, min(3600, tick))
        last_run_at = raw_sched.get("last_run_at")
        state["scheduler"]["last_run_at"] = str(last_run_at) if last_run_at else None
        summary = raw_sched.get("last_run_summary")
        state["scheduler"]["last_run_summary"] = dict(summary) if isinstance(summary, dict) else None

    raw_health = raw.get("source_health")
    if isinstance(raw_health, dict):
        cleaned_health: dict[str, dict[str, Any]] = {}
        for key, value in raw_health.items():
            if isinstance(value, dict):
                cleaned_health[str(key)] = dict(value)
        state["source_health"] = cleaned_health

    raw_history = raw.get("fetch_history")
    if isinstance(raw_history, list):
        state["fetch_history"] = [
            dict(entry) for entry in raw_history if isinstance(entry, dict)
        ][:MAX_FETCH_HISTORY]

    return state


def load_state(db: Session | None = None) -> dict[str, Any]:
    """Load Module 1 runtime state safely, recovering gracefully if missing or corrupt."""
    global _DB_STATE_CACHE, _DB_STATE_CACHE_TS
    with _LOCK:
        if _use_db_store():
            if _DB_STATE_CACHE is not None and (
                time.monotonic() - _DB_STATE_CACHE_TS
            ) < _DB_CACHE_TTL_SECONDS:
                return copy.deepcopy(_DB_STATE_CACHE)

            try:
                owns_session = db is None
                if owns_session:
                    ensure_initialized()
                    session = SessionLocal()
                else:
                    session = db
                try:
                    row = session.get(RuntimeKV, _RUNTIME_KV_KEY)
                    normalized = (
                        _default_state() if row is None else _normalize_state(row.value)
                    )
                    _DB_STATE_CACHE = copy.deepcopy(normalized)
                    _DB_STATE_CACHE_TS = time.monotonic()
                    return normalized
                finally:
                    if owns_session:
                        session.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to load sources state from DB: %s; using defaults", exc)
                return _default_state()

        path = get_state_file_path()
        if not path.exists():
            return _default_state()
        try:
            content = path.read_text(encoding="utf-8")
            parsed = json.loads(content)
            return _normalize_state(parsed)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to load sources state file %s: %s; using defaults", path, exc)
            return _default_state()


def save_state(state: dict[str, Any], db: Session | None = None) -> None:
    """Atomically write Module 1 runtime state via DB RuntimeKV or sibling temp file."""
    global _DB_STATE_CACHE, _DB_STATE_CACHE_TS
    normalized = _normalize_state(state)
    with _LOCK:
        _DB_STATE_CACHE = None
        _DB_STATE_CACHE_TS = 0.0
        if _use_db_store():
            try:
                owns_session = db is None
                if owns_session:
                    ensure_initialized()
                    session = SessionLocal()
                else:
                    session = db
                try:
                    now = _utcnow()
                    row = session.get(RuntimeKV, _RUNTIME_KV_KEY)
                    if row is None:
                        session.add(RuntimeKV(key=_RUNTIME_KV_KEY, value=normalized, updated_at=now))
                    else:
                        row.value = normalized
                        row.updated_at = now
                    session.commit()
                    _DB_STATE_CACHE = None
                    _DB_STATE_CACHE_TS = 0.0
                    return
                finally:
                    if owns_session:
                        session.close()
            except Exception as exc:  # noqa: BLE001
                logger.warning("Failed to persist sources state to DB: %s", exc)
                return

        path = get_state_file_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path: str | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=str(path.parent),
                prefix="sources_state_",
                suffix=".tmp",
                delete=False,
            ) as tmp_file:
                tmp_path = tmp_file.name
                json.dump(normalized, tmp_file, ensure_ascii=False, indent=2)
                tmp_file.flush()
            os.replace(tmp_path, path)
            tmp_path = None
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to persist sources state file %s: %s", path, exc)
        finally:
            if tmp_path and os.path.exists(tmp_path):
                try:
                    os.unlink(tmp_path)
                except OSError:
                    pass


def load_scheduler_state(db: Session | None = None) -> dict[str, Any]:
    return dict(load_state(db=db)["scheduler"])


def save_scheduler_state(
    *,
    enabled: bool,
    tick_seconds: int,
    last_run_at: str | None,
    last_run_summary: dict[str, Any] | None,
    db: Session | None = None,
) -> None:
    with _LOCK:
        state = load_state(db=db)
        state["scheduler"] = {
            "enabled": bool(enabled),
            "tick_seconds": max(60, min(3600, int(tick_seconds))),
            "last_run_at": last_run_at,
            "last_run_summary": dict(last_run_summary) if last_run_summary else None,
        }
        save_state(state, db=db)


def get_all_source_health(db: Session | None = None) -> dict[str, dict[str, Any]]:
    return dict(load_state(db=db)["source_health"])


def get_source_health(source_id: int, db: Session | None = None) -> dict[str, Any] | None:
    health_map = load_state(db=db)["source_health"]
    entry = health_map.get(str(source_id))
    return dict(entry) if isinstance(entry, dict) else None


def format_public_health(raw_health: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return frontend-facing health view (excluding internal HTTP cache validators)."""
    if not raw_health:
        return None
    return {
        "last_status": str(raw_health.get("last_status") or "live"),
        "last_error": raw_health.get("last_error"),
        "consecutive_failures": int(raw_health.get("consecutive_failures") or 0),
        "last_duration_ms": (
            int(raw_health["last_duration_ms"])
            if raw_health.get("last_duration_ms") is not None
            else None
        ),
        "last_fetched_count": int(raw_health.get("last_fetched_count") or 0),
        "last_inserted_count": int(raw_health.get("last_inserted_count") or 0),
        "last_checked_at": raw_health.get("last_checked_at"),
    }


def record_source_fetch_result(
    *,
    source_id: int,
    source_name: str,
    scope: str,
    fetch_mode: str,
    fetched_count: int,
    inserted_count: int,
    deduplicated_count: int,
    duration_ms: int,
    error_message: str | None = None,
    etag: str | None = None,
    last_modified: str | None = None,
) -> dict[str, Any]:
    """Update per-source health stats, ETag/Last-Modified cache, and fetch history ring buffer."""
    now_iso = _utcnow_iso()
    with _LOCK:
        state = load_state()
        health_map: dict[str, dict[str, Any]] = state["source_health"]
        key = str(source_id)
        prev = health_map.get(key) or {}

        if fetch_mode == "failed":
            consecutive_failures = int(prev.get("consecutive_failures") or 0) + 1
            next_etag = prev.get("etag")
            next_last_modified = prev.get("last_modified")
        else:
            consecutive_failures = 0
            next_etag = etag if etag is not None else prev.get("etag")
            next_last_modified = (
                last_modified if last_modified is not None else prev.get("last_modified")
            )

        updated_health: dict[str, Any] = {
            "last_status": fetch_mode,
            "last_error": error_message if fetch_mode == "failed" else None,
            "consecutive_failures": consecutive_failures,
            "last_duration_ms": int(duration_ms),
            "last_fetched_count": int(fetched_count),
            "last_inserted_count": int(inserted_count),
            "etag": next_etag,
            "last_modified": next_last_modified,
            "last_checked_at": now_iso,
        }
        health_map[key] = updated_health

        history_entry = {
            "timestamp": now_iso,
            "scope": scope,
            "source_id": int(source_id),
            "source_name": source_name,
            "fetch_mode": fetch_mode,
            "fetched_count": int(fetched_count),
            "inserted_count": int(inserted_count),
            "deduplicated_count": int(deduplicated_count),
            "duration_ms": int(duration_ms),
            "error_message": error_message,
        }
        history = list(state["fetch_history"])
        history.insert(0, history_entry)
        state["fetch_history"] = history[:MAX_FETCH_HISTORY]

        save_state(state)
        return dict(updated_health)


def remove_source_health(source_id: int) -> None:
    """Drop health state for a deleted source."""
    with _LOCK:
        state = load_state()
        key = str(source_id)
        if key in state["source_health"]:
            del state["source_health"][key]
            save_state(state)
