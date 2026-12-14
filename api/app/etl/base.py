"""The ETL template every source follows: extract, transform, load.

BaseETL.run() is the same for all sources. It records the run (start, end,
records fetched and stored, errors), updates the source's health, and never
raises: a failed ETL must not take the API down.
"""

from __future__ import annotations

import logging
from abc import ABC, abstractmethod
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import httpx

from app.clients.base import build_http_client
from app.clients.circuit import BreakerRegistry
from app.clients.errors import ExternalAPIError
from app.data.models import EtlRun, Record, SourceStatus
from app.data.store import Store
from app.etl.config import EtlSettings

logger = logging.getLogger(__name__)

MAX_ERRORS_KEPT = 50  # per run, so one bad feed cannot fill the database


class EtlError(Exception):
    """A run that cannot go on for a reason other than the source failing."""


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


@dataclass
class RunContext:
    """Shared by the three steps of one run."""

    run_id: str
    fetched_at: datetime
    errors: list[str] = field(default_factory=list)

    def error(self, message: str) -> None:
        if len(self.errors) < MAX_ERRORS_KEPT:
            self.errors.append(message)
        elif len(self.errors) == MAX_ERRORS_KEPT:
            self.errors.append("... more errors not kept")


class BaseETL(ABC):
    source: str  # name used in the URLs: /etl/{source}/run

    def __init__(
        self,
        store: Store,
        settings: EtlSettings,
        http_factory: Callable[[float], httpx.AsyncClient] = build_http_client,
        clock: Callable[[], datetime] = utcnow,
        breakers: BreakerRegistry | None = None,
    ) -> None:
        self.store = store
        self.breakers = breakers
        self.settings = settings
        self._http_factory = http_factory
        self._clock = clock

    # --- the three steps each source writes ------------------------------------

    @abstractmethod
    async def extract(self, ctx: RunContext, http: httpx.AsyncClient) -> list[Any]:
        """Call the source. Raise ExternalAPIError if nothing could be fetched;
        report partial failures with ctx.error() and return what was fetched."""

    @abstractmethod
    def transform(self, raw: list[Any], ctx: RunContext) -> list[Record]:
        """Turn raw items into records; report bad items with ctx.error()."""

    def breaker(self, source: str):
        return self.breakers.get(source) if self.breakers else None

    async def load(self, records: list[Record]) -> int:
        """Upsert by natural key: running twice stores nothing new."""
        return await self.store.upsert(records)

    # --- the run ---------------------------------------------------------------

    async def run(self, run: EtlRun) -> EtlRun:
        now = self._clock()
        ctx = RunContext(run_id=run.run_id, fetched_at=now)
        run = run.model_copy(update={"status": "running", "started_at": now})
        await self.store.save_run(run)
        log = {"run_id": run.run_id, "source": self.source}
        logger.info("etl run started", extra=log)

        fetched = stored = 0
        fatal: str | None = None
        try:
            async with self._http_factory(self.settings.http_timeout_seconds) as http:
                raw = await self.extract(ctx, http)
            fetched = len(raw)
            records = self.transform(raw, ctx)
            stored = await self.load(records)
        except (ExternalAPIError, EtlError) as exc:
            fatal = str(exc)
        except Exception as exc:  # a bug must not escape into the scheduler or the API
            logger.exception("etl run crashed", extra=log)
            fatal = f"unexpected error: {type(exc).__name__}: {exc}"

        if fatal:
            ctx.error(fatal)
            status = "failed"
        elif ctx.errors:
            status = "partial"
        else:
            status = "success"

        finished = self._clock()
        run = run.model_copy(update={
            "status": status,
            "finished_at": finished,
            "fetched": fetched,
            "stored": stored,
            "errors": ctx.errors,
        })
        await self.store.save_run(run)
        await self._update_status(run, finished)

        logger.info(
            "etl run finished",
            extra=log | {
                "status": status,
                "fetched": fetched,
                "stored": stored,
                "errors": len(ctx.errors),
                "duration_ms": round((finished - now).total_seconds() * 1000),
            },
        )
        return run

    async def _update_status(self, run: EtlRun, at: datetime) -> None:
        old = await self.store.get_status(self.source) or SourceStatus(source=self.source)
        update: dict[str, Any] = {"last_run_id": run.run_id}
        if run.status != "failed":  # partial still brought fresh data
            update["last_success_at"] = at
        if run.errors:
            update["last_error_at"] = at
            update["last_error"] = run.errors[-1] if run.status == "failed" else run.errors[0]
        await self.store.save_status(old.model_copy(update=update))
