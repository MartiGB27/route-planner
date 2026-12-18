"""Storage interface used by the ETL (and later by the analytics).

Store is the contract; MemoryStore implements it in memory so the ETL can be
built and tested before the database is chosen. The database version will
be another class with the same methods.

upsert() is what keeps the ETL idempotent: each record has a natural key,
and writing the same record twice changes nothing.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any, Protocol

from app.data.models import (
    Airport,
    EtlRun,
    MetarObservation,
    Record,
    Route,
    Sigmet,
    SourceStatus,
    TafForecast,
)

NATURAL_KEYS: dict[type[Record], Callable[[Any], tuple]] = {
    Airport: lambda r: (r.iata,),
    Route: lambda r: (r.origin, r.dest),
    MetarObservation: lambda r: (r.icao, r.obs_time),
    TafForecast: lambda r: (r.icao, r.issue_time),
    Sigmet: lambda r: (r.fir_id, r.series_id, r.valid_from),
}


# Names used by GET /admin/data/{kind}
DATA_KINDS: dict[str, type[Record]] = {
    "airports": Airport,
    "routes": Route,
    "metar": MetarObservation,
    "taf": TafForecast,
    "sigmet": Sigmet,
}


def natural_key(record: Record) -> tuple:
    try:
        return NATURAL_KEYS[type(record)](record)
    except KeyError:
        raise TypeError(f"no natural key for {type(record).__name__}") from None


def same_content(a: Record, b: Record) -> bool:
    """Equal apart from fetched_at: re-fetching unchanged data is not a change."""
    return a.model_dump(exclude={"fetched_at"}) == b.model_dump(exclude={"fetched_at"})


def interrupted(run: EtlRun, at: datetime) -> EtlRun:
    return run.model_copy(update={
        "status": "failed",
        "finished_at": at,
        "errors": [*run.errors, "interrupted: the API stopped before the run finished"],
    })


class Store(Protocol):
    # data
    async def upsert(self, records: Sequence[Record]) -> int: ...
    async def get_airport(self, iata: str) -> Airport | None: ...
    async def list_airports(self, country_code: str | None = None) -> list[Airport]: ...
    async def get_route(self, origin: str, dest: str) -> Route | None: ...
    async def latest_metar(self, icao: str) -> MetarObservation | None: ...
    async def metar_series(self, icao: str, start: datetime, end: datetime) -> list[MetarObservation]: ...
    async def latest_taf(self, icao: str) -> TafForecast | None: ...
    # Batch versions: one database round trip for many airports.
    async def latest_metars(self, icaos: Sequence[str]) -> dict[str, MetarObservation]: ...
    async def latest_tafs(self, icaos: Sequence[str]) -> dict[str, TafForecast]: ...
    async def routes_from(self, origin: str) -> dict[str, Route]: ...
    async def active_sigmets(self, at: datetime, firs: Sequence[str] | None = None) -> list[Sigmet]: ...
    async def list_records(self, kind: str, page: int, limit: int) -> tuple[list[Record], int]: ...
    # ETL runs
    async def save_run(self, run: EtlRun) -> None: ...
    async def get_run(self, run_id: str) -> EtlRun | None: ...
    async def last_run(self, source: str) -> EtlRun | None: ...
    async def active_run(self, source: str) -> EtlRun | None: ...
    async def list_runs(self, source: str, page: int, limit: int) -> tuple[list[EtlRun], int]: ...
    async def fail_interrupted_runs(self, at: datetime) -> int: ...
    # source health
    async def save_status(self, status: SourceStatus) -> None: ...
    async def get_status(self, source: str) -> SourceStatus | None: ...
    async def all_statuses(self) -> list[SourceStatus]: ...
    async def ping(self) -> bool: ...


class MemoryStore:
    """In-memory Store. Data is lost on restart: for development and tests."""

    def __init__(self) -> None:
        self._tables: dict[type[Record], dict[tuple, Record]] = {t: {} for t in NATURAL_KEYS}
        self._runs: dict[str, EtlRun] = {}
        self._statuses: dict[str, SourceStatus] = {}

    # --- data -----------------------------------------------------------------

    async def upsert(self, records: Sequence[Record]) -> int:
        """Insert or replace by natural key; return how many were new or changed."""
        changed = 0
        for record in records:
            table = self._tables[type(record)]
            key = natural_key(record)
            old = table.get(key)
            if old is None or not same_content(old, record):
                changed += 1
            table[key] = record  # keep the newest fetched_at either way
        return changed

    def _all(self, kind: type[Record]) -> list:
        return list(self._tables[kind].values())

    async def get_airport(self, iata: str) -> Airport | None:
        return self._tables[Airport].get((iata.upper(),))

    async def list_airports(self, country_code: str | None = None) -> list[Airport]:
        airports = self._all(Airport)
        if country_code:
            airports = [a for a in airports if a.country_code == country_code.upper()]
        return sorted(airports, key=lambda a: a.iata)

    async def get_route(self, origin: str, dest: str) -> Route | None:
        return self._tables[Route].get((origin.upper(), dest.upper()))

    async def latest_metar(self, icao: str) -> MetarObservation | None:
        mine = [m for m in self._all(MetarObservation) if m.icao == icao.upper()]
        return max(mine, key=lambda m: m.obs_time, default=None)

    async def metar_series(self, icao: str, start: datetime, end: datetime) -> list[MetarObservation]:
        return sorted(
            (m for m in self._all(MetarObservation)
             if m.icao == icao.upper() and start <= m.obs_time <= end),
            key=lambda m: m.obs_time,
        )

    async def latest_taf(self, icao: str) -> TafForecast | None:
        mine = [t for t in self._all(TafForecast) if t.icao == icao.upper()]
        return max(mine, key=lambda t: t.issue_time, default=None)

    async def latest_metars(self, icaos: Sequence[str]) -> dict[str, MetarObservation]:
        found = {icao.upper(): await self.latest_metar(icao) for icao in icaos}
        return {k: v for k, v in found.items() if v}

    async def latest_tafs(self, icaos: Sequence[str]) -> dict[str, TafForecast]:
        found = {icao.upper(): await self.latest_taf(icao) for icao in icaos}
        return {k: v for k, v in found.items() if v}

    async def routes_from(self, origin: str) -> dict[str, Route]:
        return {r.dest: r for r in self._all(Route) if r.origin == origin.upper()}

    async def active_sigmets(self, at: datetime, firs: Sequence[str] | None = None) -> list[Sigmet]:
        wanted = {f.upper() for f in firs} if firs else None
        return [
            s for s in self._all(Sigmet)
            if s.valid_from <= at <= s.valid_to and (wanted is None or s.fir_id in wanted)
        ]

    async def list_records(self, kind: str, page: int, limit: int) -> tuple[list[Record], int]:
        """Stored records of one kind, newest fetch first (raw data view)."""
        records = sorted(self._all(DATA_KINDS[kind]), key=lambda r: r.fetched_at, reverse=True)
        start = (page - 1) * limit
        return records[start:start + limit], len(records)

    # --- ETL runs -------------------------------------------------------------

    async def save_run(self, run: EtlRun) -> None:
        self._runs[run.run_id] = run

    async def get_run(self, run_id: str) -> EtlRun | None:
        return self._runs.get(run_id)

    def _runs_of(self, source: str) -> list[EtlRun]:
        return sorted(
            (r for r in self._runs.values() if r.source == source),
            key=lambda r: r.created_at,
            reverse=True,
        )

    async def last_run(self, source: str) -> EtlRun | None:
        runs = self._runs_of(source)
        return runs[0] if runs else None

    async def active_run(self, source: str) -> EtlRun | None:
        return next((r for r in self._runs_of(source) if r.active), None)

    async def list_runs(self, source: str, page: int, limit: int) -> tuple[list[EtlRun], int]:
        runs = self._runs_of(source)
        start = (page - 1) * limit
        return runs[start:start + limit], len(runs)

    async def fail_interrupted_runs(self, at: datetime) -> int:
        """At startup: runs left queued or running by a previous process will
        never finish; mark them failed so they do not block new runs."""
        count = 0
        for run in [r for r in self._runs.values() if r.active]:
            self._runs[run.run_id] = interrupted(run, at)
            count += 1
        return count

    # --- source health --------------------------------------------------------

    async def save_status(self, status: SourceStatus) -> None:
        self._statuses[status.source] = status

    async def get_status(self, source: str) -> SourceStatus | None:
        return self._statuses.get(source)

    async def all_statuses(self) -> list[SourceStatus]:
        return sorted(self._statuses.values(), key=lambda s: s.source)

    async def ping(self) -> bool:
        return True
