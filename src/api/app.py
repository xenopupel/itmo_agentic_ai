import asyncio
import json
import time
import uuid
from fastapi import FastAPI
from fastapi.responses import StreamingResponse, Response, JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from prometheus_client import generate_latest, CONTENT_TYPE_LATEST
from pydantic import BaseModel
from loguru import logger

from src.orchestrator import graph
from src.core.redis_cache import redis_ping
from src.core import metrics
from src.core.config import settings
from src.core.metrics import _RollingRate

api = FastAPI(title="Steam Game Finder")
api.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

_non_empty_rolling = _RollingRate()


class QueryRequest(BaseModel):
    query: str
    session_id: str | None = None


@api.post("/search")
async def search(req: QueryRequest):
    metrics.sse_connection_total.inc()
    start = time.monotonic()
    sse_queue: asyncio.Queue = asyncio.Queue()
    request_id = str(uuid.uuid4())

    initial = {
        "request_id": request_id,
        "raw_query": req.query,
        "sse_queue": sse_queue,
        "warnings": [],
        "degraded": [],
    }

    async def run():
        try:
            final = await graph.ainvoke(initial)
            has_games = not final.get("rejected", False) and bool(final.get("explanations"))
            metrics.non_empty_rate.set(_non_empty_rolling.record(has_games))
            await sse_queue.put({
                "event": "done",
                "data": {
                    "status": "ok",
                    "warnings": final.get("warnings", []),
                    "degraded": final.get("degraded", []),
                    "rejected": final.get("rejected", False),
                    "reject_reason": final.get("reject_reason"),
                },
            })
        except Exception as e:
            logger.exception("search pipeline error")
            await sse_queue.put({"event": "error", "data": {"message": str(e)}})
        finally:
            await sse_queue.put(None)

    asyncio.create_task(run())

    async def stream():
        first_content_recorded = False
        while True:
            try:
                item = await asyncio.wait_for(sse_queue.get(), timeout=40)
            except asyncio.TimeoutError:
                yield "event: error\ndata: {\"message\": \"timeout\"}\n\n"
                break
            if item is None:
                break
            metrics.sse_events_emitted_total.labels(event=item["event"]).inc()
            if not first_content_recorded and item["event"] == "ready_meta":
                metrics.request_latency_seconds.labels(stage="first_content").observe(
                    time.monotonic() - start
                )
                first_content_recorded = True
            yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"
        metrics.request_latency_seconds.labels(stage="end_to_end").observe(
            time.monotonic() - start
        )

    return StreamingResponse(stream(), media_type="text/event-stream")


@api.get("/healthz")
async def healthz():
    return {"status": "ok"}


@api.get("/readyz")
async def readyz():
    redis_ok = await redis_ping()
    qdrant_ok = True
    if settings.qdrant_url != "local":
        try:
            from qdrant_client import QdrantClient
            client = QdrantClient(url=settings.qdrant_url)
            qdrant_ok = client.collection_exists(settings.qdrant_collection)
        except Exception:
            qdrant_ok = False

    degraded = [] if redis_ok else ["redis"]
    if not qdrant_ok:
        return JSONResponse({"status": "not_ready", "degraded": degraded + ["qdrant"]}, status_code=503)
    return {"status": "degraded" if degraded else "ok", "degraded": degraded}


@api.get("/metrics")
async def prometheus_metrics():
    return Response(generate_latest(), media_type=CONTENT_TYPE_LATEST)
