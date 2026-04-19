"""SSE channel protocol and implementations.

The SseChannel protocol is injected into RequestState at request start.
Graph nodes call emit() as a side-effect — they never check connectivity.

Implementations:
  NullChannel  — no-op, used in tests and offline contexts (Phase 0+1).
  QueueChannel — asyncio.Queue-backed, wired to HTTP SSE response (Phase 6).

Reference: docs/specs/orchestrator.md §5
"""

from __future__ import annotations

from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class SseChannel(Protocol):
    """Side-channel for streaming events to the client during graph execution."""

    async def emit(self, event: str, data: dict[str, Any]) -> None:
        """Push a named event to the outgoing SSE stream.

        Must be a no-op when the client has disconnected.
        """
        ...


class NullChannel:
    """Discards all events silently.

    Used in: unit tests, offline batch runs, contexts without HTTP transport.
    Replace with QueueChannel in Phase 6 (serving layer).
    """

    async def emit(self, event: str, data: dict[str, Any]) -> None:
        return None
