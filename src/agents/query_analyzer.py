import json
from src.tools.llm import chat
from src.core.state import RequestState

_SYSTEM = """You are a Steam game search query parser. Extract from the user query:
- phrases: 1-4 English semantic concepts/genres to search for
- filters: price_max (USD float), release_year (int) — only if explicitly mentioned
- sort: "relevance" | "reviews" | "release_date"

Return JSON only, no explanation:
{"phrases": ["souls-like", "co-op"], "filters": {}, "sort": "relevance"}"""


def _parse(raw: str) -> dict:
    raw = raw.strip()
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())


async def query_analyzer(state: RequestState) -> dict:
    query = state["cleaned_query"]
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": query},
    ]
    try:
        result = _parse(await chat(messages, max_tokens=200))
        phrases = result.get("phrases") or [query]
        return {
            "phrases": phrases[:4],
            "filters": result.get("filters") or {},
            "sort": result.get("sort") or "relevance",
        }
    except Exception:
        return {
            "phrases": [query],
            "filters": {},
            "sort": "relevance",
            "degraded": (state.get("degraded") or []) + ["analyzer_degraded"],
        }
