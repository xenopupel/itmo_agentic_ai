import json
from src.tools.llm import chat
from src.core.state import RequestState

_SYSTEM = """You are a game relevance judge. Given a user query and game descriptions,
decide which games genuinely match the user's intent.

Return JSON only:
{"decisions": [{"app_id": 123, "passed": true, "reason": "short reason"}]}

Be strict — reject games that only superficially match tags but miss the actual intent.
"""


def _parse(raw: str) -> dict:
    raw = raw.strip()
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())


async def relevance_filter(state: RequestState) -> dict:
    games = state.get("games") or []
    query = state.get("raw_query") or ""
    sse_queue = state.get("sse_queue")

    if not games:
        return {"passed": []}

    games_text = "\n\n".join(
        f"app_id: {g['app_id']}\nname: {g['name']}\n"
        f"description: {g.get('short_description', '')[:300]}"
        for g in games
    )
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": f"User query: {query}\n\nGames:\n{games_text}"},
    ]

    try:
        result = _parse(await chat(messages, max_tokens=400))
        decisions = {d["app_id"]: d["passed"] for d in result.get("decisions", [])}
        passed = [g for g in games if decisions.get(g["app_id"], True)]
        if sse_queue:
            await sse_queue.put({"event": "filter_decision", "data": result.get("decisions", [])})
        return {"passed": passed}
    except Exception:
        return {
            "passed": games,
            "degraded": (state.get("degraded") or []) + ["filter_disabled"],
        }
