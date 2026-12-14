"""Shared HTTP call for every external API client.

All resilience rules for external calls live here (N1):
- an explicit timeout on every call,
- retries with exponential backoff, only for transient failures
  (timeouts, connection errors, 5xx, 429), honouring Retry-After,
- no retries for other 4xx,
- one log line per attempt.

The source-specific clients (airportmiles.py, aviationweather.py) only
build URLs and call request_json().
"""

from __future__ import annotations

import logging
import time
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import TYPE_CHECKING, Any

import httpx
from tenacity import (
    AsyncRetrying,
    RetryCallState,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from app.clients.errors import PermanentError, TransientError, is_transient_status

if TYPE_CHECKING:
    from app.clients.circuit import CircuitBreaker

logger = logging.getLogger(__name__)

# Defaults; later these come from core/config.py settings.
DEFAULT_TIMEOUT_SECONDS = 10.0
DEFAULT_MAX_ATTEMPTS = 3
DEFAULT_BACKOFF_BASE = 1.0  # seconds: waits ~1, 2, 4... between attempts
DEFAULT_MAX_BACKOFF = 30.0
USER_AGENT = "route-planner/0.1 (UdL Distributed Computing project)"


def build_http_client(timeout: float = DEFAULT_TIMEOUT_SECONDS) -> httpx.AsyncClient:
    """HTTP client with an explicit timeout. Reuse one per ETL run."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(timeout),
        headers={"User-Agent": USER_AGENT},
        follow_redirects=True,
    )


def parse_retry_after(value: str | None) -> float | None:
    """Seconds to wait from a Retry-After header (number or HTTP date)."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=timezone.utc)
    return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())


def _backoff(base: float, cap: float):
    """Exponential backoff, but use Retry-After when the source sends it."""
    exponential = wait_exponential(multiplier=base, max=cap)

    def wait(retry_state: RetryCallState) -> float:
        exc = retry_state.outcome.exception() if retry_state.outcome else None
        if isinstance(exc, TransientError) and exc.retry_after is not None:
            return min(exc.retry_after, cap)
        return exponential(retry_state)

    return wait


async def _request_once(
    client: httpx.AsyncClient,
    url: str,
    *,
    source: str,
    params: dict[str, Any] | None,
    attempt: int,
) -> Any:
    """One GET, turned into JSON or one of our exceptions."""
    started = time.perf_counter()
    log_extra = {"source": source, "url": url, "params": params, "attempt": attempt}

    try:
        response = await client.get(url, params=params)
    except httpx.TimeoutException as exc:
        logger.warning("external call timed out", extra=log_extra)
        raise TransientError(source, f"timeout ({type(exc).__name__})", url=url) from exc
    except httpx.TransportError as exc:  # DNS failure, refused connection...
        logger.warning("external call failed to connect", extra=log_extra)
        raise TransientError(source, f"connection error ({type(exc).__name__})", url=url) from exc

    log_extra |= {
        "status_code": response.status_code,
        "duration_ms": round((time.perf_counter() - started) * 1000),
    }
    code = response.status_code

    if response.is_success:
        logger.info("external call succeeded", extra=log_extra)
        # aviationweather.gov answers 204 with an empty body when there is no data.
        if code == 204 or not response.content:
            return None
        try:
            return response.json()
        except ValueError as exc:
            raise PermanentError(source, "response is not valid JSON", status_code=code, url=url) from exc

    if is_transient_status(code):
        logger.warning("external call failed, transient", extra=log_extra)
        raise TransientError(
            source,
            "transient HTTP error",
            status_code=code,
            url=url,
            retry_after=parse_retry_after(response.headers.get("Retry-After")),
        )

    logger.warning("external call failed, permanent", extra=log_extra)
    raise PermanentError(source, "HTTP error", status_code=code, url=url)


async def request_json(
    client: httpx.AsyncClient,
    url: str,
    *,
    source: str,
    params: dict[str, Any] | None = None,
    max_attempts: int = DEFAULT_MAX_ATTEMPTS,
    backoff_base: float = DEFAULT_BACKOFF_BASE,
    max_backoff: float = DEFAULT_MAX_BACKOFF,
    breaker: "CircuitBreaker | None" = None,
) -> Any:
    """GET a JSON resource with timeout and retries.

    Returns the parsed JSON, or None when the source has no data (204).
    Raises TransientError once attempts run out, PermanentError at once.
    With a circuit breaker, a paused source raises CircuitOpenError at once.
    """
    if breaker is None:
        return await _with_retries(client, url, source=source, params=params, max_attempts=max_attempts,
                                   backoff_base=backoff_base, max_backoff=max_backoff)
    breaker.before_call()
    try:
        result = await _with_retries(client, url, source=source, params=params, max_attempts=max_attempts,
                                     backoff_base=backoff_base, max_backoff=max_backoff)
    except TransientError as exc:
        breaker.record_failure(exc)
        if breaker.state == "open":
            logger.warning("circuit opened", extra={"source": source, "failures": breaker.failures})
        raise
    except PermanentError:
        breaker.record_success()  # the source answered: it is up, the request was wrong
        raise
    breaker.record_success()
    return result


async def _with_retries(
    client: httpx.AsyncClient,
    url: str,
    *,
    source: str,
    params: dict[str, Any] | None,
    max_attempts: int,
    backoff_base: float,
    max_backoff: float,
) -> Any:
    retrying = AsyncRetrying(
        stop=stop_after_attempt(max_attempts),
        wait=_backoff(backoff_base, max_backoff),
        retry=retry_if_exception_type(TransientError),
        reraise=True,
    )
    async for attempt in retrying:
        with attempt:
            return await _request_once(
                client,
                url,
                source=source,
                params=params,
                attempt=attempt.retry_state.attempt_number,
            )
    raise AssertionError("unreachable")  # tenacity either returns or raises
