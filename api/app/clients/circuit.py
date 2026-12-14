"""Circuit breaker per external source (optional enhancement of N1).

After CIRCUIT_FAILURE_THRESHOLD calls in a row fail for a transient reason
(each call already retried), the circuit opens: for CIRCUIT_RESET_SECONDS
calls to that source fail at once with CircuitOpenError, without touching the
network. Then one trial call is let through (half-open): if it works the
circuit closes, if not it opens again.

This protects a source that is struggling (no more retries piling up on it)
and makes runs fail in milliseconds instead of waiting for timeouts.

    closed --N failures--> open --timeout--> half_open --success--> closed
                             ^                    |
                             +------failure-------+
"""

from __future__ import annotations

import time
from collections.abc import Callable
from datetime import datetime, timezone

from app.clients.errors import TransientError


class CircuitOpenError(TransientError):
    """The source is paused by its circuit breaker; nothing was sent."""


class CircuitBreaker:
    def __init__(
        self,
        name: str,
        failure_threshold: int = 3,
        reset_seconds: float = 300,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.name = name
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self.state = "closed"
        self.failures = 0  # consecutive
        self.last_error: str | None = None
        self.opened_at: datetime | None = None  # for display
        self._opened_clock = 0.0
        self._trial_running = False

    def _seconds_left(self) -> float:
        return max(0.0, self.reset_seconds - (self._clock() - self._opened_clock))

    def before_call(self) -> None:
        """Raise CircuitOpenError if the call must not be made."""
        if self.state == "open":
            if self._seconds_left() > 0:
                raise CircuitOpenError(
                    self.name, "circuit open: calls paused after repeated failures",
                    retry_after=round(self._seconds_left()),
                )
            self.state = "half_open"
        if self.state == "half_open":
            if self._trial_running:
                raise CircuitOpenError(self.name, "circuit half-open: a trial call is in progress")
            self._trial_running = True

    def record_success(self) -> None:
        self.state = "closed"
        self.failures = 0
        self.opened_at = None
        self._trial_running = False

    def record_failure(self, error: Exception) -> None:
        self.failures += 1
        self.last_error = str(error)
        if self.state == "half_open" or self.failures >= self.failure_threshold:
            self.state = "open"
            self._opened_clock = self._clock()
            self.opened_at = datetime.now(timezone.utc)
        self._trial_running = False

    def snapshot(self) -> dict:
        return {
            "circuit": self.state,
            "consecutive_failures": self.failures,
            "opened_at": self.opened_at.isoformat() if self.opened_at else None,
            "retry_in_seconds": round(self._seconds_left()) if self.state == "open" else None,
            "last_error": self.last_error,
        }


class BreakerRegistry:
    """One breaker per source, shared by every ETL that calls it."""

    def __init__(self, failure_threshold: int = 3, reset_seconds: float = 300,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.failure_threshold = failure_threshold
        self.reset_seconds = reset_seconds
        self._clock = clock
        self._breakers: dict[str, CircuitBreaker] = {}

    def get(self, source: str) -> CircuitBreaker:
        if source not in self._breakers:
            self._breakers[source] = CircuitBreaker(
                source, self.failure_threshold, self.reset_seconds, self._clock)
        return self._breakers[source]

    def snapshot(self) -> dict[str, dict]:
        return {name: b.snapshot() for name, b in sorted(self._breakers.items())}
