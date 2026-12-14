"""Platform usage statistics for the admin dashboard (C2): requests per
endpoint, per user, and error rates. Kept in memory since startup."""

from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock


@dataclass
class _Counts:
    requests: int = 0
    errors: int = 0  # status >= 400
    total_ms: float = 0.0

    def add(self, status: int, duration_ms: float) -> None:
        self.requests += 1
        self.errors += status >= 400
        self.total_ms += duration_ms

    def summary(self) -> dict:
        return {
            "requests": self.requests,
            "errors": self.errors,
            "error_rate": round(self.errors / self.requests, 4) if self.requests else 0.0,
            "avg_ms": round(self.total_ms / self.requests, 1) if self.requests else 0.0,
        }


class UsageStats:
    def __init__(self) -> None:
        self.since = datetime.now(timezone.utc)
        self._lock = Lock()
        self._total = _Counts()
        self._by_endpoint: dict[str, _Counts] = defaultdict(_Counts)
        self._by_user: dict[str, _Counts] = defaultdict(_Counts)
        self._by_status: Counter[int] = Counter()

    def record(self, endpoint: str, status: int, duration_ms: float, user_id: str | None) -> None:
        with self._lock:
            self._total.add(status, duration_ms)
            self._by_endpoint[endpoint].add(status, duration_ms)
            self._by_user[user_id or "anonymous"].add(status, duration_ms)
            self._by_status[status] += 1

    def snapshot(self) -> dict:
        with self._lock:
            return {
                "since": self.since,
                "total": self._total.summary(),
                "by_status": {str(k): v for k, v in sorted(self._by_status.items())},
                "by_endpoint": sorted(
                    ({"endpoint": k, **v.summary()} for k, v in self._by_endpoint.items()),
                    key=lambda e: e["requests"], reverse=True,
                ),
                "by_user": sorted(
                    ({"user_id": k, **v.summary()} for k, v in self._by_user.items()),
                    key=lambda u: u["requests"], reverse=True,
                ),
            }
