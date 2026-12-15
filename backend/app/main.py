"""FastAPI application entrypoint for ContentForge."""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.core.config import settings
from app.core.database import ensure_initialized
from app.core.image_gen import get_image_config_status
from app.core.model_settings import custom_provider, use_providers
from app.core.model_settings import router as settings_router
from app.core.responses import ok
from app.modules.articles.router import router as articles_router
from app.modules.sources.router import router as sources_router
from app.modules.studio.router import router as studio_router
from app.modules.templates.router import router as templates_router
from app.modules.topics.router import router as topics_router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    """Initialize database schema and built-in resources on startup."""
    ensure_initialized()
    yield


app = FastAPI(
    title=settings.APP_NAME,
    version="0.1.0",
    description="ContentForge（图文线中台）后端 API —— 覆盖采集、简报、模板库、成稿工作台与复盘闭环",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.CORS_ORIGINS,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/api/v1/health", tags=["System"], dependencies=[Depends(use_providers)])
def health_check() -> dict[str, Any]:
    """Liveness and runtime mode probe."""
    custom = custom_provider("writing")
    mode = "openai" if custom else settings.LLM_MODE.strip().lower()
    is_live_llm = mode in {"openai", "deepseek"}
    image_status = get_image_config_status()
    return ok(
        {
            "status": "ok",
            "llm_mode": mode,
            "llm_model": custom.model if custom else settings.LLM_MODEL if is_live_llm else None,
            "llm_configured": bool(custom) or (is_live_llm and bool(settings.LLM_API_KEY.strip())),
            "image_mode": image_status["mode"],
            "image_configured": image_status["configured"],
            "database": "sqlite" if settings.DATABASE_URL.startswith("sqlite") else "postgres",
            "modules": ["sources", "topics", "templates", "studio", "articles"],
        }
    )


app.include_router(settings_router, prefix="/api/v1/settings", tags=["System"])
app.include_router(
    sources_router,
    prefix="/api/v1/sources",
    tags=["Module 1: Sources 信息源管理"],
)
app.include_router(
    topics_router,
    prefix="/api/v1/topics",
    tags=["Module 2: Topics 今日可写清单"],
)
app.include_router(
    templates_router,
    dependencies=[Depends(use_providers)],
    prefix="/api/v1/templates",
    tags=["Module 3: Templates 模板库"],
)
app.include_router(
    studio_router,
    dependencies=[Depends(use_providers)],
    prefix="/api/v1/studio",
    tags=["Module 4: Studio 成稿工作台"],
)
app.include_router(
    articles_router,
    prefix="/api/v1/articles",
    tags=["Module 5: Articles 稿件与复盘"],
)
