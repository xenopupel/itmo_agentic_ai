import asyncio
from src.tools.llm import chat
from src.core.state import RequestState

_SEM = asyncio.Semaphore(4)

_SYSTEM = """Write 1-2 sentences explaining why this game matches the user's query.
Be specific — mention concrete features from the game info. Plain text only, no markdown."""


async def _explain(game: dict, query: str) -> tuple[int, str | None]:
    info = (
        f"Name: {game['name']}\n"
        f"Description: {game.get('short_description', '')}\n"
        f"Genres: {', '.join(game.get('genres', []))}"
    )
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": f"Query: {query}\n\nGame:\n{info}"},
    ]
    async with _SEM:
        try:
            text = await chat(messages, max_tokens=150)
            return game["app_id"], text.strip()
        except Exception:
            return game["app_id"], None


async def explainer(state: RequestState) -> dict:
    passed = state.get("passed") or []
    query = state.get("raw_query") or ""
    sse_queue = state.get("sse_queue")

    results = await asyncio.gather(*[_explain(g, query) for g in passed])

    explanations = {}
    for app_id, text in results:
        explanations[app_id] = text
        if sse_queue and text:
            await sse_queue.put({"event": "explanation", "data": {"app_id": app_id, "text": text}})

    return {"explanations": explanations}
