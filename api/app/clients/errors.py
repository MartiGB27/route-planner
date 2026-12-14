"""Errors raised by the external API clients.

Every failure of a call to an external source ends up as one of these
exceptions, so the rest of the code (ETL, health, analytics) never has to
know about httpx or HTTP status codes.

- TransientError: worth retrying (timeouts, connection errors, 5xx, 429).
- PermanentError: retrying will not help (other 4xx, invalid payload).
"""

from __future__ import annotations


class ExternalAPIError(Exception):
    """Base class for any failed call to an external source."""

    def __init__(
        self,
        source: str,
        message: str,
        *,
        status_code: int | None = None,
        url: str | None = None,
    ) -> None:
        super().__init__(message)
        self.source = source
        self.message = message
        self.status_code = status_code
        self.url = url

    def __str__(self) -> str:
        status = f" (HTTP {self.status_code})" if self.status_code else ""
        return f"[{self.source}] {self.message}{status}"

    def to_dict(self) -> dict:
        """Safe representation for logs, ETL run records and /health."""
        return {
            "type": type(self).__name__,
            "source": self.source,
            "message": self.message,
            "status_code": self.status_code,
            "url": self.url,
        }


class TransientError(ExternalAPIError):
    """A failure that may succeed if retried later."""

    def __init__(
        self,
        source: str,
        message: str,
        *,
        status_code: int | None = None,
        url: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(source, message, status_code=status_code, url=url)
        self.retry_after = retry_after

    def to_dict(self) -> dict:
        data = super().to_dict()
        data["retry_after"] = self.retry_after
        return data


class PermanentError(ExternalAPIError):
    """A failure that will not succeed if retried."""


def is_transient_status(status_code: int) -> bool:
    """Retry policy for HTTP status codes: 429 and any 5xx are transient."""
    return status_code == 429 or 500 <= status_code < 600
