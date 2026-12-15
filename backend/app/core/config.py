"""Application configuration powered by Pydantic Settings."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Annotated, Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

_BACKEND_DIR = Path(__file__).resolve().parents[2]
_ROOT_DIR = Path(__file__).resolve().parents[3]


def _normalize_database_url(raw_url: str) -> str:
    cleaned = (raw_url or "").strip()
    if cleaned.startswith("postgres://"):
        return "postgresql+psycopg://" + cleaned[len("postgres://") :]
    if cleaned.startswith("postgresql://"):
        return "postgresql+psycopg://" + cleaned[len("postgresql://") :]
    return cleaned


def _resolve_default_database_url() -> str:
    for env_key in ("DATABASE_URL", "DATABASE_URL_POOLED", "POSTGRES_URL"):
        candidate = (os.getenv(env_key) or "").strip()
        if candidate:
            return _normalize_database_url(candidate)
    if (os.getenv("VERCEL") or "").strip():
        return "sqlite:////tmp/contentforge.db"
    return "sqlite:///./data/contentforge.db"


class Settings(BaseSettings):
    """Runtime settings loaded from root ../.env, backend/.env, and environment variables."""

    model_config = SettingsConfigDict(
        env_file=(str(_ROOT_DIR / ".env"), str(_BACKEND_DIR / ".env"), ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    APP_NAME: str = "ContentForge API"
    DATABASE_URL: str = Field(default_factory=_resolve_default_database_url)
    LLM_MODE: str = "openai"  # "openai" | "deepseek"
    LLM_API_KEY: str = ""
    LLM_BASE_URL: str = "https://api.openai.com/v1"
    LLM_MODEL: str = "gpt-4o-mini"
    LLM_TIMEOUT_SECONDS: float = 120.0
    IMAGE_MODE: str = "placeholder"  # "placeholder" | "openai_compatible"
    IMAGE_API_KEY: str = ""
    IMAGE_BASE_URL: str = ""
    IMAGE_MODEL: str = ""
    IMAGE_TIMEOUT_SECONDS: float = 90.0
    CRON_SECRET: str = ""
    CORS_ORIGINS: Annotated[list[str], NoDecode] = [
        "http://localhost:3000",
        "http://127.0.0.1:3000",
        "http://localhost:5173",
        "http://127.0.0.1:5173",
    ]
    DEFAULT_IP_NAME: str = "AI 提效实战派"
    DEFAULT_IP_KEYWORDS: Annotated[list[str], NoDecode] = [
        "AI",
        "Agent",
        "大模型",
        "效率工具",
        "工作流",
        "开源",
    ]

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _validate_database_url(cls, value: Any) -> str:
        raw = str(value).strip() if value is not None else ""
        if not raw:
            return _resolve_default_database_url()
        return _normalize_database_url(raw)

    @field_validator("CORS_ORIGINS", "DEFAULT_IP_KEYWORDS", mode="before")
    @classmethod
    def _parse_str_list(cls, value: Any) -> list[str]:
        if isinstance(value, list):
            return [str(item).strip() for item in value if str(item).strip()]
        if isinstance(value, str):
            raw = value.strip()
            if not raw:
                return []
            if raw.startswith("["):
                parsed = json.loads(raw)
                if isinstance(parsed, list):
                    return [str(item).strip() for item in parsed if str(item).strip()]
            return [part.strip() for part in raw.split(",") if part.strip()]
        return value

    def model_post_init(self, context: Any, /) -> None:
        origins = list(self.CORS_ORIGINS)
        for env_key in ("VERCEL_URL", "VERCEL_PROJECT_PRODUCTION_URL"):
            host = (os.getenv(env_key) or "").strip().removeprefix("https://").removeprefix("http://")
            if host:
                origin = f"https://{host}"
                if origin not in origins:
                    origins.append(origin)
        self.CORS_ORIGINS = origins


settings = Settings()
