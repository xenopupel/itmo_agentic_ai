import asyncio
import json
import uuid
from fastapi import FastAPI
from fastapi.responses import StreamingResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from loguru import logger

from src.orchestrator import graph

api = FastAPI(title="Steam Game Finder")
api.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])


class QueryRequest(BaseModel):
    query: str
    session_id: str | None = None


@api.post("/search")
async def search(req: QueryRequest):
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
        while True:
            try:
                item = await asyncio.wait_for(sse_queue.get(), timeout=40)
            except asyncio.TimeoutError:
                yield "event: error\ndata: {\"message\": \"timeout\"}\n\n"
                break
            if item is None:
                break
            yield f"event: {item['event']}\ndata: {json.dumps(item['data'])}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@api.get("/healthz")
async def healthz():
    return {"status": "ok"}
