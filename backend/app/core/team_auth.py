"""One team account, independently revocable browser sessions."""

import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import get_db
from app.core.models import RuntimeKV, utcnow
from app.core.responses import ok

router = APIRouter()
Db = Annotated[Session, Depends(get_db)]
COOKIE = "cf_team"
SESSION_AGE = timedelta(days=7)
WINDOW = timedelta(minutes=10)
_IMAGE = re.compile(r"/api/v1/studio/articles/\d+/(?:assets/[a-f0-9]{64}|images/[\w-]+)")


def password_hash(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode(), bytes.fromhex(salt), 600_000)
    return f"{salt}:{digest.hex()}"


def _secret() -> str:
    if not settings.TEAM_USERNAME.strip():
        return ""
    value = settings.TEAM_PASSWORD_HASH.get_secret_value().strip()
    return value if re.fullmatch(r"[0-9a-f]{32}:[0-9a-f]{64}", value) else ""


def _session_key(token: str) -> str:
    # Renaming the account or rotating the password revokes all previous sessions.
    material = f"{settings.TEAM_USERNAME.strip()}:{_secret()}:{token}"
    return "team:session:" + hashlib.sha256(material.encode()).hexdigest()


def _authenticated(request: Request, db: Session) -> bool:
    token = request.cookies.get(COOKIE)
    if not token or not _secret():
        return False
    return db.scalar(select(RuntimeKV.key).where(
        RuntimeKV.key == _session_key(token), RuntimeKV.updated_at > utcnow() - SESSION_AGE,
    )) is not None


def _signature(path: str, expiry: str) -> str:
    return hmac.new(_secret().encode(), f"wechat:{expiry}:{path}".encode(), "sha256").hexdigest()


def sign_export_images(html: str) -> str:
    """Give the WeChat importer temporary access to just the exported image paths."""
    expiry = str(int(time.time()) + 3600)

    def sign(match: re.Match) -> str:
        path = match[1]
        return f'{match[0]}?expires={expiry}&amp;sig={_signature(path, expiry)}'

    return re.sub(r'<img src="(?:https?://[^/"]+)?(' + _IMAGE.pattern + r')(?=")', sign, html)


def _signed_image(request: Request) -> bool:
    expiry = request.query_params.get("expires", "")
    sig = request.query_params.get("sig", "")
    path = request.scope["path"]
    return bool(
        request.method == "GET" and _secret() and _IMAGE.fullmatch(path)
        and re.fullmatch("[0-9]{10}", expiry) and int(expiry) > time.time()
        and sig.isascii() and hmac.compare_digest(sig, _signature(path, expiry))
    )


def _check_origin(request: Request) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"}:
        origin = request.headers.get("origin")
        if request.headers.get("sec-fetch-site") == "cross-site" or (
            origin and origin != str(request.base_url).rstrip("/") and origin not in settings.CORS_ORIGINS
        ):
            raise HTTPException(403, "请从本站提交请求。")


def require_team(request: Request, response: Response, db: Db) -> None:
    response.headers["Cache-Control"] = "private, no-store"
    if request.scope["path"] == "/api/v1/sources/cron/fetch-due":
        # This route always enforces a separate Bearer secret.
        return
    _check_origin(request)
    if not _signed_image(request) and not _authenticated(request, db):
        raise HTTPException(401, "请先登录工作台。", headers={"Cache-Control": "no-store"})


@router.get("/session")
def session(request: Request, response: Response, db: Db) -> dict:
    response.headers["Cache-Control"] = "private, no-store"
    return ok({"authenticated": _authenticated(request, db), "configured": bool(_secret())})


def _login(db: Session, username: str, password: str, host: str) -> str:
    secret = _secret()
    if not secret:
        raise HTTPException(503, "请联系管理员配置登录账号。")
    # Serialize attempts per address across serverless workers before hashing.
    key = "team:attempt:" + hashlib.sha256(host.encode()).hexdigest()
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": key})
    else:
        db.execute(text("BEGIN IMMEDIATE"))
    now = utcnow()
    attempts = db.get(RuntimeKV, key)
    state = attempts.value if attempts else {}
    if state.get("until", 0) <= now.timestamp():
        state = {"until": (now + WINDOW).timestamp(), "count": 0}
    if state["count"] >= 8:
        raise HTTPException(429, "尝试次数过多，请在 10 分钟后重试。")
    valid_user = hmac.compare_digest(username.encode(), settings.TEAM_USERNAME.strip().encode())
    valid_password = hmac.compare_digest(password_hash(password, secret.split(":")[0]), secret)
    if not valid_user or not valid_password:
        db.merge(RuntimeKV(key=key, value={**state, "count": state["count"] + 1}))
        db.commit()
        raise HTTPException(401, "账号或密码不正确。")
    if attempts:
        db.delete(attempts)
    token = secrets.token_urlsafe(32)
    db.add(RuntimeKV(key=_session_key(token), value={}, updated_at=now))
    db.commit()
    return token


@router.post("/login")
async def login(request: Request, response: Response, db: Db) -> dict:
    _check_origin(request)
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "请提交 JSON。")
    try:
        data = await request.json()
    except ValueError as exc:
        raise HTTPException(400, "无效请求。") from exc
    username = data.get("username") if isinstance(data, dict) else None
    password = data.get("password") if isinstance(data, dict) else None
    if not isinstance(username, str) or not 1 <= len(username.strip()) <= 128 or not username.isprintable():
        raise HTTPException(400, "请输入有效的账号。")
    if not isinstance(password, str) or not 1 <= len(password) <= 256 or not password.isprintable():
        raise HTTPException(400, "请输入有效的密码。")
    host = request.client.host if request.client else "unknown"
    if os.getenv("VERCEL"):
        host = request.headers.get("x-real-ip", host)
    token = await run_in_threadpool(_login, db, username.strip(), password, host)
    response.headers["Cache-Control"] = "private, no-store"
    response.set_cookie(
        COOKIE, token, max_age=int(SESSION_AGE.total_seconds()), path="/api/v1",
        httponly=True, samesite="strict", secure=request.url.scheme == "https"
        or request.url.hostname not in {"localhost", "127.0.0.1", "testserver"},
    )
    return ok({"authenticated": True})


@router.post("/logout")
def logout(request: Request, response: Response, db: Db) -> dict:
    _check_origin(request)
    token = request.cookies.get(COOKIE)
    if token:
        db.execute(delete(RuntimeKV).where(RuntimeKV.key == _session_key(token)))
        db.commit()
    response.delete_cookie(COOKIE, path="/api/v1")
    response.headers["Cache-Control"] = "private, no-store"
    return ok({"authenticated": False})


def expire_sessions(db: Session, now: datetime) -> None:
    for prefix, ttl in (("team:session:", SESSION_AGE), ("team:attempt:", WINDOW)):
        db.execute(delete(RuntimeKV).where(
            RuntimeKV.key.startswith(prefix), RuntimeKV.updated_at <= now - ttl,
        ))


if __name__ == "__main__":
    from getpass import getpass

    password = getpass("团队密码（至少 16 个字符）: ")
    if not (16 <= len(password) <= 256 and password.isprintable()) or password != getpass("确认密码: "):
        raise SystemExit("密码长度或格式不符合要求，或两次输入不一致。")
    print("TEAM_PASSWORD_HASH=" + password_hash(password))
