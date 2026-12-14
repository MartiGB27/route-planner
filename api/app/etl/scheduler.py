"""Runs each ETL on its own interval, in the background (A2).

Call start_scheduler() from the FastAPI lifespan and shutdown_scheduler()
when the app stops. The jobs only call runner.start(), which returns at once,
so the scheduler never blocks the API.
"""

from __future__ import annotations

import logging
from datetime import timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.etl.base import utcnow
from app.etl.config import EtlSettings
from app.etl.runner import EtlRunner

logger = logging.getLogger(__name__)


def intervals(settings: EtlSettings) -> dict[str, timedelta]:
    return {
        "airports": timedelta(hours=settings.etl_airports_interval_h),
        "metar": timedelta(minutes=settings.etl_metar_interval_min),
        "taf": timedelta(minutes=settings.etl_taf_interval_min),
        "sigmet": timedelta(minutes=settings.etl_sigmet_interval_min),
    }


async def _scheduled_run(runner: EtlRunner, source: str) -> None:
    try:
        await runner.start(source, triggered_by="scheduler")
    except Exception as exc:  # e.g. the database is down: try again next time
        logger.warning("scheduled etl run not started",
                       extra={"source": source, "error": f"{type(exc).__name__}: {exc}"[:300]})


def start_scheduler(runner: EtlRunner, settings: EtlSettings) -> AsyncIOScheduler | None:
    """Schedule every source. The first runs start shortly after startup:
    airports first, the weather sources a bit later because they need the
    ICAO codes the airports ETL stores."""
    if not settings.etl_enabled:
        logger.info("etl scheduler disabled (ETL_ENABLED=false)")
        return None

    scheduler = AsyncIOScheduler(timezone="UTC")
    first_delay = {"airports": 5, "metar": 60, "taf": 70, "sigmet": 80}  # seconds
    now = utcnow()
    for source, every in intervals(settings).items():
        if source not in runner.sources:
            continue
        scheduler.add_job(
            _scheduled_run,
            "interval",
            seconds=every.total_seconds(),
            args=[runner, source],
            id=f"etl-{source}",
            next_run_time=now + timedelta(seconds=first_delay.get(source, 10)),
            max_instances=1,
            coalesce=True,  # after a pause, run once instead of catching up
        )
    scheduler.start()
    logger.info("etl scheduler started", extra={"sources": runner.sources})
    return scheduler


def shutdown_scheduler(scheduler: AsyncIOScheduler | None) -> None:
    if scheduler is not None:
        scheduler.shutdown(wait=False)
