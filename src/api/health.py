"""Health and readiness endpoints.

/healthz  — liveness: process is alive.
/readyz   — readiness: all required dependencies are reachable.
             Qdrant and LLM are hard deps (503 on failure).
             Redis is soft dep (200 with cache_disabled degraded flag).
             Probes added in Phase 2 when tool layer is wired.
/metrics  — Prometheus exposition format (stub until Phase 7).

Reference: docs/specs/serving.md §7, docs/specs/observability.md §4
"""

from fastapi import APIRouter
from fastapi.responses import PlainTextResponse

router = APIRouter(tags=["health"])


@router.get("/healthz", summary="Liveness probe")
async def healthz() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/readyz", summary="Readiness probe")
async def readyz() -> dict[str, object]:
    # TODO Phase 2+: add real Qdrant /collections, LLM /v1/models, Redis PING checks.
    # On Qdrant/LLM failure → raise HTTPException(503).
    # On Redis failure → include in checks with "degraded" status, still return 200.
    return {
        "status": "ok",
        "checks": {
            "qdrant": "not_probed",
            "llm": "not_probed",
            "redis": "not_probed",
        },
    }


@router.get(
    "/metrics",
    response_class=PlainTextResponse,
    summary="Prometheus metrics exposition",
)
async def metrics() -> str:
    # TODO Phase 7: generate Prometheus text format via prometheus_client.generate_latest()
    return "# TODO: prometheus exporter wired in Phase 7\n"
