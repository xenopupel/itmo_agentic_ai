"""Request state and all Pydantic DTOs.

RequestState is the single source of truth for a pipeline execution.
It is passed between LangGraph nodes as an immutable-by-convention dict
of partial updates.

This module also contains stub DTOs for tools (AppDetails, PlayerCount,
SearchResult, TagCandidate) — the full normalization logic is added in Phase 2.

Reference:
  docs/specs/memory.md §1.1–1.2
  docs/specs/tools.md §1.4, §2.5, §3.4
  docs/specs/retriever.md §6
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import ConfigDict, Field
from pydantic import BaseModel

from src.core.types import AppType, PlayerCountStatus, SortMode, TagWidth
from src.core.sse_channel import SseChannel

# ---------------------------------------------------------------------------
# Degraded mode flags (system-design §7.1)
# ---------------------------------------------------------------------------


class DegradedFlag(BaseModel):
    code: str          # one of DegradedCode literals, kept str for extensibility
    reason: str        # human-readable explanation for trace
    node: str          # which graph node raised this flag


# ---------------------------------------------------------------------------
# Query Analyzer output (specs/memory.md §1.2)
# ---------------------------------------------------------------------------


class QueryFilters(BaseModel):
    release_year_min: int | None = None
    release_year_max: int | None = None
    price_max_minor: int | None = None    # in minor currency units (kopecks/cents)
    language: str | None = None


class AnalyzerResult(BaseModel):
    phrases: list[str]
    filters: QueryFilters
    sort: SortMode = "relevance"


# ---------------------------------------------------------------------------
# Tag Selector output (specs/memory.md §1.2, retriever.md §6)
# ---------------------------------------------------------------------------


class TagSet(BaseModel):
    tag_ids: list[int]
    tag_names: list[str]
    width: TagWidth
    ladder_step: int        # 0..3


class TagCandidate(BaseModel):
    """Single tag returned by Qdrant vector search (retriever.md §6)."""
    tag_id: int
    name: str
    description_short: str
    score: float            # cosine similarity; practice range 0.2..0.9
    matched_phrase: str


# ---------------------------------------------------------------------------
# Tool DTOs — Steam appdetails (specs/tools.md §1.4)
# ---------------------------------------------------------------------------


class PriceDTO(BaseModel):
    currency: str
    amount_minor: int       # price after discount in minor units
    formatted: str | None = None


class AppDetails(BaseModel):
    """Normalised Steam appdetails response.

    Populated by the Tool Layer in Phase 2.
    Fields use Python-native types — raw Steam quirks (HTML, string genre ids)
    are resolved during normalization.
    """

    app_id: int
    success: bool
    type: AppType = "unknown"
    name: str | None = None
    is_free: bool = False
    short_description: str | None = None   # after strip_html + truncate
    about_html: str | None = None          # sanitized HTML for Explainer
    header_image: str | None = None
    price: PriceDTO | None = None
    platforms: dict[str, bool] = Field(default_factory=dict)
    genres: list[str] = Field(default_factory=list)
    categories: list[str] = Field(default_factory=list)
    release_date_raw: str | None = None    # localised string as-is from Steam
    coming_soon: bool = False
    recommendations_total: int | None = None
    developers: list[str] = Field(default_factory=list)
    publishers: list[str] = Field(default_factory=list)
    fetched_at: datetime = Field(default_factory=datetime.utcnow)
    cache_hit: bool = False


# ---------------------------------------------------------------------------
# Tool DTOs — Steam player count (specs/tools.md §3.4)
# ---------------------------------------------------------------------------


class PlayerCount(BaseModel):
    """Online player count for a single app_id."""

    app_id: int
    player_count: int | None       # None on soft_fail / error
    collected_at: datetime = Field(default_factory=datetime.utcnow)
    status: PlayerCountStatus
    cache_hit: bool = False


# ---------------------------------------------------------------------------
# Tool DTOs — Steam search/results (specs/tools.md §2.5)
# ---------------------------------------------------------------------------


class SearchFilters(BaseModel):
    tags: list[int]
    cc: str
    sort_by: str | None = None


class SearchItem(BaseModel):
    app_id: int
    name: str
    logo_url: str
    rank: int               # position in Steam search result list


class SearchResult(BaseModel):
    filters: SearchFilters
    items: list[SearchItem]
    items_raw_count: int
    extraction_success_rate: float
    fetched_at: datetime = Field(default_factory=datetime.utcnow)
    cache_hit: bool = False


# ---------------------------------------------------------------------------
# Enricher output (specs/memory.md §1.2)
# ---------------------------------------------------------------------------


class GameCandidate(BaseModel):
    """A game after enrichment: appdetails + online count + ranking scores."""

    app_id: int
    name: str
    appdetails: AppDetails
    player_count: PlayerCount | None = None
    tag_match_score: float = 0.0    # cosine score from Tag Selector
    rank_score: float = 0.0         # rule-based composite (system-design §3.2)


# ---------------------------------------------------------------------------
# Root request state (specs/memory.md §1.1)
# ---------------------------------------------------------------------------


class RequestState(BaseModel):
    """Single source of truth for one pipeline execution.

    Passed between LangGraph nodes; each node returns a partial dict
    which LangGraph merges into a new state copy.

    The `sse_channel` field is excluded from serialisation — it holds a
    live transport reference that has no JSON representation.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # Identity
    request_id: str                             # UUIDv4, trace root
    session_id: str | None = None               # UUIDv4 from frontend, optional

    # Input
    raw_query: str                              # original text (not persisted to logs)
    cleaned_query: str | None = None            # after guardrail_input

    # Pipeline outputs (filled by successive nodes)
    analyzer_result: AnalyzerResult | None = None
    ladder: list[TagSet] | None = None
    chosen_set: TagSet | None = None
    app_ids: list[int] | None = None            # after Searcher
    games: list[GameCandidate] | None = None    # after Enricher
    passed: list[GameCandidate] | None = None   # after Relevance Filter
    explanations: dict[int, str] | None = None  # app_id → explanation text

    # Meta
    warnings: list[str] = Field(default_factory=list)
    degraded: list[DegradedFlag] = Field(default_factory=list)
    trace_ids: dict[str, str] = Field(default_factory=dict)   # node → span_id

    # Transport — excluded from JSON serialisation
    sse_channel: Any = Field(default=None, exclude=True)

    def with_channel(self, channel: SseChannel) -> "RequestState":
        """Return a copy of the state with the SSE channel attached."""
        copy = self.model_copy()
        object.__setattr__(copy, "sse_channel", channel)
        return copy
