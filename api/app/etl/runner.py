"""Starts ETL runs in the background and keeps one run per source at a time.

POST /etl/{source}/run calls start(): it records a queued run and returns at
once (HTTP 202); the work continues in an asyncio task. The scheduler uses
the same start().
"""

from __future__ import annotations

import asyncio
import logging
import uuid

from app.clients.circuit import BreakerRegistry
from app.data.models import EtlRun
from app.data.store import Store
from app.etl.base import BaseETL, utcnow
from app.etl.config import EtlSettings
from app.etl.sources.airports_etl import AirportsETL
from app.etl.sources.weather_etl import MetarETL, SigmetETL, TafETL

logger = logging.getLogger(__name__)

ETL_CLASSES: dict[str, type[BaseETL]] = {
    cls.source: cls for cls in (AirportsETL, MetarETL, TafETL, SigmetETL)
}


class UnknownSourceError(KeyError):
    """The API turns this into 404."""


class EtlRunner:
    def __init__(self, store: Store, etls: dict[str, BaseETL], breakers: BreakerRegistry | None = None) -> None:
        self.store = store
        self.etls = etls
        self.breakers = breakers or BreakerRegistry()
        self._locks = {source: asyncio.Lock() for source in etls}
        self._tasks: set[asyncio.Task] = set()  # keep references until done

    @property
    def sources(self) -> list[str]:
        return list(self.etls)

    def _etl(self, source: str) -> BaseETL:
        try:
            return self.etls[source]
        except KeyError:
            raise UnknownSourceError(source) from None

    async def _queue(self, source: str, triggered_by: str) -> tuple[EtlRun, bool]:
        """Create a queued run, or return the one already active (idempotent)."""
        self._etl(source)
        async with self._locks[source]:
            active = await self.store.active_run(source)
            if active:
                return active, False
            run = EtlRun(
                run_id=str(uuid.uuid4()),
                source=source,
                status="queued",
                triggered_by=triggered_by,
                created_at=utcnow(),
            )
            await self.store.save_run(run)
            return run, True

    async def start(self, source: str, triggered_by: str) -> EtlRun:
        """Queue a run and execute it in the background. Returns immediately."""
        run, _ = await self.submit(source, triggered_by)
        return run

    async def submit(self, source: str, triggered_by: str) -> tuple[EtlRun, bool]:
        """Like start(), and also says whether a new run was created
        (False: one was already active and is returned instead)."""
        run, created = await self._queue(source, triggered_by)
        if created:
            task = asyncio.create_task(self.etls[source].run(run), name=f"etl-{source}")
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        else:
            logger.info("etl run already active", extra={"source": source, "run_id": run.run_id})
        return run, created

    async def run_now(self, source: str, triggered_by: str) -> EtlRun:
        """Run and wait for the result (startup, tests, command line)."""
        run, created = await self._queue(source, triggered_by)
        if not created:
            return run
        return await self.etls[source].run(run)

    async def wait_all(self) -> None:
        """Wait for background runs, for example at shutdown or in tests."""
        if self._tasks:
            await asyncio.gather(*self._tasks, return_exceptions=True)


def build_runner(store: Store, settings: EtlSettings, **etl_kwargs) -> EtlRunner:
    """One instance of each ETL, sharing the store, the settings and one
    circuit breaker per external source."""
    breakers = etl_kwargs.pop("breakers", None) or BreakerRegistry(
        settings.circuit_failure_threshold, settings.circuit_reset_seconds)
    etls = {source: cls(store, settings, breakers=breakers, **etl_kwargs) for source, cls in ETL_CLASSES.items()}
    return EtlRunner(store, etls, breakers)
