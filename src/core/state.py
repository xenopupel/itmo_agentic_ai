from typing import Any, Optional
from typing_extensions import TypedDict


class RequestState(TypedDict, total=False):
    request_id: str
    raw_query: str
    cleaned_query: Optional[str]

    # query_analyzer output
    phrases: list[str]
    filters: dict
    sort: str

    # tag_selector output — list of tag-name lists, narrow → wide
    ladder: list[list[str]]

    # searcher output
    app_ids: list[int]

    # enricher output
    games: list[dict]

    # relevance_filter output
    passed: list[dict]

    # explainer + guardrail_output
    explanations: dict

    # meta
    warnings: list[str]
    degraded: list[str]
    rejected: bool
    reject_reason: str

    # SSE side-channel — asyncio.Queue injected by the API layer
    sse_queue: Optional[Any]
