import asyncio
import json
from functools import lru_cache

from sentence_transformers import SentenceTransformer
from pathlib import Path
from qdrant_client import QdrantClient

from src.tools.llm import chat
from src.core.config import settings
from src.core.state import RequestState

_SYSTEM = """You are a Steam tag expert. Given search phrases and candidate Steam tags,
build a fallback ladder from narrow (specific) to wide (general).

Return JSON only:
{"ladder": [
  ["Tag1", "Tag2", "Tag3"],
  ["Tag1", "Tag2"],
  ["Tag2"]
]}

Rules:
- 2-4 steps, each is a list of tag names from the candidates
- Step 1: most specific; last step: single most general tag
- Only use tag names exactly as given in candidates
"""


@lru_cache(maxsize=1)
def _model() -> SentenceTransformer:
    return SentenceTransformer("BAAI/bge-small-en-v1.5")


@lru_cache(maxsize=1)
def _qdrant() -> QdrantClient:
    # Если QDRANT_URL = "local" — используем файловое хранилище без сервера
    if settings.qdrant_url == "local":
        path = str(Path(__file__).parent.parent.parent / "data" / "qdrant")
        return QdrantClient(path=path)
    return QdrantClient(url=settings.qdrant_url)


def _parse_ladder(raw: str) -> list[list[str]]:
    raw = raw.strip()
    if "```" in raw:
        raw = raw.split("```")[1]
        if raw.startswith("json"):
            raw = raw[4:]
    return json.loads(raw.strip())["ladder"]


async def tag_selector(state: RequestState) -> dict:
    phrases = state.get("phrases") or [state.get("cleaned_query", "")]
    loop = asyncio.get_event_loop()

    # Embed each phrase and search Qdrant
    candidates: dict[str, float] = {}
    for phrase in phrases:
        vec = await loop.run_in_executor(None, _model().encode, phrase)
        results = await loop.run_in_executor(
            None,
            lambda v=vec: _qdrant().query_points(
                collection_name=settings.qdrant_collection,
                query=v.tolist(),
                limit=settings.top_k_tags,
            ).points,
        )
        for r in results:
            name = r.payload["name"]
            if r.score > candidates.get(name, -1):
                candidates[name] = r.score

    if not candidates:
        fallback = [[p] for p in phrases[:3]]
        return {
            "ladder": fallback,
            "degraded": (state.get("degraded") or []) + ["tag_selector_empty"],
        }

    top = sorted(candidates.items(), key=lambda x: -x[1])[:20]
    cands_text = "\n".join(f"- {name} ({score:.2f})" for name, score in top)
    messages = [
        {"role": "system", "content": _SYSTEM},
        {"role": "user", "content": f"Phrases: {phrases}\n\nCandidates:\n{cands_text}"},
    ]

    try:
        ladder = _parse_ladder(await chat(messages, max_tokens=300))
        known = set(candidates.keys())
        valid = [[t for t in step if t in known] for step in ladder]
        valid = [s for s in valid if s]
        if not valid:
            raise ValueError("empty")
        return {"ladder": valid}
    except Exception:
        names = [n for n, _ in top[:6]]
        return {
            "ladder": [names[:3], names[:2], names[:1]] if len(names) >= 3 else [names],
            "degraded": (state.get("degraded") or []) + ["tag_selector_degraded"],
        }
