import time
from enum import Enum


class State(Enum):
    CLOSED = "closed"
    OPEN = "open"
    HALF_OPEN = "half_open"


class CircuitBreakerOpenError(Exception):
    pass


class CircuitBreaker:
    """
    Sliding-window circuit breaker.
    Thread-safe enough for asyncio (single-thread event loop).
    """

    def __init__(
        self,
        name: str,
        failure_threshold: int = 10,
        window_s: float = 60.0,
        open_duration_s: float = 30.0,
    ):
        self.name = name
        self.failure_threshold = failure_threshold
        self.window_s = window_s
        self.open_duration_s = open_duration_s

        self._state = State.CLOSED
        self._failure_times: list[float] = []
        self._opened_at: float | None = None

    @property
    def state(self) -> State:
        if self._state == State.OPEN:
            assert self._opened_at is not None
            if time.monotonic() - self._opened_at >= self.open_duration_s:
                self._state = State.HALF_OPEN
        return self._state

    def record_success(self) -> None:
        if self._state in (State.OPEN, State.HALF_OPEN):
            self._state = State.CLOSED
            self._failure_times.clear()

    def record_failure(self) -> None:
        now = time.monotonic()
        cutoff = now - self.window_s
        self._failure_times = [t for t in self._failure_times if t >= cutoff]
        self._failure_times.append(now)
        if len(self._failure_times) >= self.failure_threshold:
            self._state = State.OPEN
            self._opened_at = now

    def allow_request(self) -> bool:
        """Returns True if a request should proceed."""
        return self.state != State.OPEN

    def check(self) -> None:
        """Raise CircuitBreakerOpenError if breaker is open."""
        if not self.allow_request():
            raise CircuitBreakerOpenError(
                f"Circuit breaker '{self.name}' is OPEN"
            )
