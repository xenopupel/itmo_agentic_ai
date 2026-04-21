import time
from collections import deque

from prometheus_client import Counter, Gauge, Histogram

# ---------------------------------------------------------------------------
# Tool layer (steam.py)
# ---------------------------------------------------------------------------

steam_call_total = Counter(
    "steam_call_total",
    "Steam HTTP calls",
    ["host", "endpoint", "status_code"],
)

steam_call_success_rate = Gauge(
    "steam_call_success_rate",
    "Rolling success rate per endpoint (60 s window)",
    ["host", "endpoint"],
)

cache_hit_rate = Gauge(
    "cache_hit_rate",
    "Redis cache hit rate per endpoint (60 s window)",
    ["endpoint"],
)

steam_circuit_breaker_state = Gauge(
    "steam_circuit_breaker_state",
    "Circuit breaker state: 0=closed 1=open 2=half_open",
    ["host"],
)

# ---------------------------------------------------------------------------
# Request / SSE (app.py)
# ---------------------------------------------------------------------------

request_latency_seconds = Histogram(
    "request_latency_seconds",
    "Request latency by pipeline stage",
    ["stage"],
    buckets=[0.1, 0.5, 1, 2, 5, 10, 18, 25, 35, 60],
)

sse_connection_total = Counter(
    "sse_connection_total",
    "Total SSE connections opened",
)

sse_events_emitted_total = Counter(
    "sse_events_emitted_total",
    "SSE events emitted by event type",
    ["event"],
)

non_empty_rate = Gauge(
    "non_empty_rate",
    "Fraction of requests returning ≥1 game (60 s rolling window)",
)

# ---------------------------------------------------------------------------
# LLM (llm.py)
# ---------------------------------------------------------------------------

llm_call_total = Counter(
    "llm_call_total",
    "LLM calls by model and status",
    ["model", "status"],
)


# ---------------------------------------------------------------------------
# Rolling-rate helper
# ---------------------------------------------------------------------------

class _RollingRate:
    """Sliding-window success/hit rate — asyncio-safe (single-thread event loop)."""

    def __init__(self, window_s: float = 60.0) -> None:
        self._window = window_s
        self._events: deque[tuple[float, bool]] = deque()

    def record(self, success: bool) -> float:
        now = time.monotonic()
        cutoff = now - self._window
        self._events.append((now, success))
        while self._events and self._events[0][0] < cutoff:
            self._events.popleft()
        total = len(self._events)
        return sum(1 for _, s in self._events if s) / total if total else 1.0
