import re
from src.core.state import RequestState

_INJECT_RE = re.compile(
    r"ignore (previous|all) instructions|system prompt|jailbreak",
    re.IGNORECASE,
)
_URL_RE = re.compile(r"https?://(?!store\.steampowered\.com)\S+")


def guardrail_input(state: RequestState) -> dict:
    query = (state.get("raw_query") or "").strip()

    if len(query) < 3:
        return {"rejected": True, "reject_reason": "empty_query", "cleaned_query": None}

    if _INJECT_RE.search(query):
        return {"rejected": True, "reject_reason": "injection_attempt", "cleaned_query": None}

    return {
        "rejected": False,
        "cleaned_query": query[:500],
        "warnings": [],
        "degraded": [],
    }


def guardrail_output(state: RequestState) -> dict:
    explanations = state.get("explanations") or {}
    cleaned = {}
    for app_id, text in explanations.items():
        if text:
            text = _URL_RE.sub("", text).strip()[:300]
            cleaned[app_id] = text
    return {"explanations": cleaned}
