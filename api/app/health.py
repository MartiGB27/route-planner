"""GET /health: the database and each external source (N1).

A source is:
- ok:       its last success is recent and nothing failed after it;
- degraded: its last success is recent, but a later run failed or was partial;
- down:     no success within its threshold (stored data is getting old);
- unknown:  it has never run.
The threshold is the larger of STALE_AFTER_MIN and twice the source's interval.
The response is 503 only when the database does not answer.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse

from app.core.deps import get_etl_settings, get_runner, get_store
from app.data.models import SourceStatus
from app.data.store import Store
from app.etl.config import EtlSettings
from app.etl.runner import EtlRunner
from app.etl.scheduler import intervals

router = APIRouter(tags=["health"])

DB_TIMEOUT_SECONDS = 2


def source_health(status: SourceStatus | None, threshold: timedelta, now: datetime) -> dict:
    if status is None or (status.last_success_at is None and status.last_error_at is None):
        return {"status": "unknown"}
    age = (now - status.last_success_at) if status.last_success_at else None
    if age is None or age > threshold:
        state = "down"
    elif status.last_error_at and status.last_error_at >= status.last_success_at:
        state = "degraded"
    else:
        state = "ok"
    return {
        "status": state,
        "last_success_at": status.last_success_at,
        "data_age_minutes": round(age.total_seconds() / 60) if age is not None else None,
        "last_error_at": status.last_error_at,
        "last_error": status.last_error,
        "last_run_id": status.last_run_id,
    }


async def _database_ok(store: Store) -> bool:
    try:
        return await asyncio.wait_for(store.ping(), DB_TIMEOUT_SECONDS)
    except Exception:
        return False


@router.get("/health")
async def health(
    store: Store = Depends(get_store),
    runner: EtlRunner = Depends(get_runner),
    settings: EtlSettings = Depends(get_etl_settings),
):
    now = datetime.now(timezone.utc)
    database_ok = await _database_ok(store)
    every = intervals(settings)
    stale = timedelta(minutes=settings.stale_after_min)

    sources = {}
    if database_ok:
        for source in runner.sources:
            threshold = max(stale, 2 * every.get(source, stale))
            sources[source] = source_health(await store.get_status(source), threshold, now)

    providers = runner.breakers.snapshot()  # circuit breaker of each external API
    states = {s["status"] for s in sources.values()}
    open_circuit = any(p["circuit"] != "closed" for p in providers.values())
    overall = "down" if not database_ok else "degraded" if (states - {"ok"} or open_circuit) else "ok"
    body = {
        "status": overall,
        "time": now.isoformat(),
        "database": {"status": "ok" if database_ok else "down"},
        "sources": sources,
        "providers": providers,
    }
    return JSONResponse(status_code=200 if database_ok else 503,
                        content=_jsonable(body))


def _jsonable(value):
    if isinstance(value, dict):
        return {k: _jsonable(v) for k, v in value.items()}
    if isinstance(value, datetime):
        return value.isoformat()
    return value
