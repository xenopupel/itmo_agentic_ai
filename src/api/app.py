"""FastAPI application factory.

Usage:
    uvicorn src.api.app:create_app --factory --reload --port 8000

create_app() is called once at startup. Future phases add routers here:
  Phase 5–6: app.include_router(search.router)   # LangGraph /v1/search + SSE

Reference: docs/specs/serving.md §5
"""

from __future__ import annotations

import sys
from contextlib import asynccontextmanager
from typing import AsyncGenerator

from fastapi import FastAPI
from loguru import logger

from src.core.config import get_settings
from src.api.health import router as health_router


def _configure_logging(level: str) -> None:
    logger.remove()
    logger.add(
        sys.stdout,
        level=level,
        serialize=True,           # JSON output (docs/specs/observability.md §3)
        enqueue=True,             # thread-safe async logging
        backtrace=True,
        diagnose=False,           # disable in prod to avoid leaking locals
    )


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    settings = get_settings()
    logger.info(
        "backend starting",
        phase="0+1",
        llm_primary_url=settings.llm_primary_url,
        llm_primary_model=settings.llm_primary_model,
        llm_fallback_mode=settings.llm_fallback_mode,
    )
    yield
    logger.info("backend shutting down")


def create_app() -> FastAPI:
    settings = get_settings()
    _configure_logging(settings.log_level)

    app = FastAPI(
        title="itmo_a2a backend",
        version="0.1.0",
        description="AI Steam Game Finder — LangGraph + tag-RAG + vLLM",
        lifespan=_lifespan,
    )

    app.include_router(health_router)

    # Phase 5–6: add LangGraph search router here
    # from src.api.search import router as search_router
    # app.include_router(search_router, prefix="/v1")

    return app
