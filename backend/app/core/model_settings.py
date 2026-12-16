"""Browser overrides and fixed server-side OpenAI Next defaults."""

from __future__ import annotations

import asyncio
import ipaddress
import json
import socket
from collections.abc import AsyncIterator
from contextvars import ContextVar
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Annotated, Any

import httpx
from cryptography.fernet import Fernet, InvalidToken
from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.core.config import settings
from app.core.database import get_db
from app.core.models import RuntimeKV
from app.core.responses import ok

_COOKIE_AGE = 180 * 86400
_KEY = "model_cookie_key_v1"
_LABELS = {"writing": "写作", "image": "生图"}
_DEFAULT_URL = "https://api.openai-next.com/v1"
_DEFAULT_MODELS = {"writing": "gpt-6.3-astra", "image": "gpt-image-2.6"}
DbSession = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class Provider:
    base_url: str
    model: str
    api_key: str = field(repr=False)


_current: ContextVar[dict[str, Provider] | None] = ContextVar("model_settings", default=None)


def custom_provider(kind: str) -> Provider | None:
    return (_current.get() or {}).get(kind)


def _default_provider(kind: str) -> Provider | None:
    key = settings.OPENAI_NEXT_API_KEY.get_secret_value().strip()
    return Provider(_DEFAULT_URL, _DEFAULT_MODELS[kind], key) if key else None


def active_provider(kind: str) -> Provider | None:
    return custom_provider(kind) or _default_provider(kind)


@lru_cache(maxsize=8)
def _cipher(engine: Engine) -> Fernet:
    with Session(engine) as db:
        return _load_key(db)


def _load_key(db: Session) -> Fernet:
    # Share the encryption key across serverless instances. Credentials stay in cookies.
    row = db.get(RuntimeKV, _KEY)
    if row is None:
        key = Fernet.generate_key()
        db.add(RuntimeKV(key=_KEY, value={"key": key.decode()}))
        try:
            db.commit()
            return Fernet(key)
        except IntegrityError:
            db.rollback()
            row = db.get_one(RuntimeKV, _KEY)
    return Fernet(row.value["key"])


def _read(request: Request, db: DbSession) -> dict[str, Provider]:
    providers = {}
    cipher = None
    for kind in _LABELS:
        value = request.cookies.get(f"cf_{kind}")
        if not value:
            continue
        cipher = cipher or _cipher(db.get_bind())
        try:
            data = json.loads(cipher.decrypt(value, ttl=_COOKIE_AGE))
        except InvalidToken:
            continue
        if data.pop("kind") == kind:
            providers[kind] = Provider(**data)
    return providers


async def use_providers(
    response: Response, providers: Annotated[dict[str, Provider], Depends(_read)]
) -> AsyncIterator[None]:
    if providers or settings.OPENAI_NEXT_API_KEY:
        response.headers["Cache-Control"] = "private, no-store"
    token = _current.set(providers)
    try:
        yield
    finally:
        _current.reset(token)


async def _pin_public_host(request: httpx.Request) -> None:
    # Connect directly to the checked address, retaining Host and TLS verification.
    host = request.url.raw_host.decode()
    try:
        records = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM), 8
        )
    except (OSError, TimeoutError, UnicodeError) as exc:
        raise HTTPException(502, "无法解析 API 地址，请在设置中检查域名。") from exc
    ips = [ipaddress.ip_address(item[4][0]) for item in records]
    if not ips or any(not ip.is_global or ip.is_multicast or ip.is_reserved for ip in ips):
        raise HTTPException(400, "自定义 API 仅支持公网 HTTPS 地址。")
    request.extensions["sni_hostname"] = host
    request.url = request.url.copy_with(host=str(min(ips, key=lambda ip: ip.version)))


def public_https_client(timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        timeout=timeout, trust_env=False, event_hooks={"request": [_pin_public_host]}
    )


def model_http_client(kind: str, timeout: float) -> httpx.AsyncClient:
    if active_provider(kind):
        return public_https_client(timeout)
    return httpx.AsyncClient(timeout=timeout)


def _validate(kind: str, data: Any) -> Provider:
    label = _LABELS[kind]
    if not isinstance(data, dict) or any(not isinstance(v, str) for v in data.values()):
        raise HTTPException(400, f"{label} API 配置格式错误。")
    base = data.get("base_url", "").strip().rstrip("/")
    model = data.get("model", "").strip()
    key = data.get("api_key", "").strip()
    try:
        url = httpx.URL(base)
    except httpx.InvalidURL:
        url = httpx.URL()
    if (
        url.scheme != "https"
        or not url.host
        or url.port not in (None, 443)
        or url.userinfo
        or "?" in base
        or "#" in base
        or "\\" in base
        or "%" in url.host
        or len(base.encode()) > 512
        or "." not in url.host
        or url.host.endswith(".local")
    ):
        raise HTTPException(400, f"{label} API 请填写公网 HTTPS 地址，不含账号或查询参数。")
    try:
        literal = ipaddress.ip_address(url.host)
    except ValueError:
        pass
    else:
        if not literal.is_global or literal.is_multicast or literal.is_reserved:
            raise HTTPException(400, f"{label} API 仅支持公网地址。")
    if not model or len(model.encode()) > 160 or not model.isprintable():
        raise HTTPException(400, f"请填写有效的{label}模型名。")
    # Never inherit the site key when a client supplies a model or destination.
    previous = custom_provider(kind)
    if not key and previous and previous.base_url == base:
        key = previous.api_key
    if not key or len(key) > 1024 or not key.isascii() or not key.isprintable() or " " in key:
        raise HTTPException(400, f"请填写有效的{label} API Key，更换地址需重新填写。")
    return Provider(base, model, key)


router = APIRouter(dependencies=[Depends(use_providers)])


@router.get("/models")
def read_models(response: Response) -> dict[str, Any]:
    response.headers["Cache-Control"] = "private, no-store"
    result = {
        "defaults": {
            "base_url": _DEFAULT_URL,
            **_DEFAULT_MODELS,
            "configured": _default_provider("writing") is not None,
        }
    }
    for kind in _LABELS:
        custom = custom_provider(kind)
        result[kind] = {
            "base_url": custom.base_url if custom else "",
            "model": custom.model if custom else "",
        }
    return ok(result)


async def _read_json(request: Request) -> Any:
    # Parse locally so validation failures never echo input secrets.
    if request.headers.get("content-type", "").split(";")[0] != "application/json":
        raise HTTPException(415, "请提交 JSON 配置。")
    try:
        return await request.json()
    except ValueError as exc:
        raise HTTPException(400, "配置格式错误。") from exc


@router.post("/models/{kind}/test")
async def test_model(kind: str, request: Request, response: Response) -> dict[str, Any]:
    """Exercise the same adapters as Studio with a fixed prompt and no persistence."""
    from app.core.image_gen import get_image_generator_client
    from app.core.llm import get_llm_client

    if kind not in _LABELS:
        raise HTTPException(404, "未知的 API 类型。")
    data = await _read_json(request)
    candidate = _default_provider(kind) if data is None else _validate(kind, data)
    if candidate is None:
        raise HTTPException(503, "站点尚未配置默认 API。")
    response.headers["Cache-Control"] = "private, no-store"
    token = _current.set({kind: candidate})
    try:
        if kind == "writing":
            await get_llm_client().test_connection()
            return ok({"connected": True})
        result = await get_image_generator_client().generate_image(
            prompt="A single green leaf on a plain white background, no text",
            aspect_ratio="1:1",
            style="editorial_minimal",
            usage="inline",
            alt_text="连接测试",
        )
        return ok({"connected": True, "image_url": result["image_url"]})
    finally:
        _current.reset(token)


@router.patch("/models")
async def save_models(request: Request, response: Response, db: DbSession) -> dict[str, Any]:
    changes = await _read_json(request)
    if not isinstance(changes, dict) or not changes or changes.keys() - _LABELS.keys():
        raise HTTPException(400, "请选择写作或生图 API。")
    updates = {k: _validate(k, v) if v is not None else None for k, v in changes.items()}
    cipher = await run_in_threadpool(_cipher, db.get_bind()) if any(updates.values()) else None
    response.headers["Cache-Control"] = "private, no-store"
    for kind, provider in updates.items():
        name = f"cf_{kind}"
        if provider is None:
            response.delete_cookie(name, path="/api/v1")
            continue
        assert cipher
        raw = json.dumps({"kind": kind, **vars(provider)}, ensure_ascii=False).encode()
        response.set_cookie(
            name,
            cipher.encrypt(raw).decode(),
            path="/api/v1",
            max_age=_COOKIE_AGE,
            httponly=True,
            samesite="strict",
            secure=request.url.scheme == "https"
            or request.url.hostname not in {"localhost", "127.0.0.1", "testserver"},
        )
    return ok({"saved": True})
