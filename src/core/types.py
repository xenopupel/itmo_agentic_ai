"""Shared type aliases used across the codebase."""

from typing import Literal

# Degraded-mode codes (system-design §7.1, specs/memory.md §1.2)
DegradedCode = Literal[
    "analyzer_degraded",
    "filter_disabled",
    "explanation_missing",
    "explanations_disabled",
    "timeout",
    "llm_fallback",
    "online_unavailable",
    "cache_disabled",
    "steam_search_unavailable",
    "partial_enrichment",
]

# Sorting modes returned by Query Analyzer (specs/memory.md §1.2)
SortMode = Literal["relevance", "release_desc", "price_asc", "reviews_desc"]

# Tag ladder widths (specs/retriever.md, specs/memory.md §1.2)
TagWidth = Literal["narrow", "medium", "wide", "last_resort"]

# Steam appdetails `type` field (specs/tools.md §1.4)
AppType = Literal["game", "dlc", "software", "demo", "music", "video", "unknown"]

# Player count fetch status (specs/tools.md §3.4)
PlayerCountStatus = Literal["ok", "soft_fail", "error"]

# LLM fallback adapter mode (specs/serving.md §2)
FallbackMode = Literal["mock", "real"]

# Log levels
LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR"]
