"""/etl: run an ETL by hand and see its results and history (A3). Admin only."""

from __future__ import annotations

from datetime import datetime

from fastapi import APIRouter, Depends, Path, Query
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.auth.models import User
from app.auth.schemas import Page
from app.core.deps import get_runner, get_store, require_admin
from app.core.errors import ApiError
from app.data.models import EtlRun
from app.data.store import Store
from app.etl.runner import EtlRunner

router = APIRouter(prefix="/etl", tags=["etl"])

Source = Path(description="ETL source: airports, metar, taf or sigmet", pattern=r"^[a-z_]{1,32}$")


class EtlRunOut(BaseModel):
    run_id: str
    source: str
    status: str
    triggered_by: str
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    fetched: int
    stored: int
    errors: list[str]


class RunAccepted(BaseModel):
    run_id: str
    source: str
    status: str
    already_running: bool
    results_url: str


def _check_source(source: str, runner: EtlRunner) -> None:
    if source not in runner.sources:
        raise ApiError(404, "unknown_source", f"Unknown ETL source '{source}'",
                       details={"sources": runner.sources})


@router.post("/{source}/run", status_code=202, response_model=RunAccepted)
async def start_run(
    source: str = Source,
    admin: User = Depends(require_admin),
    runner: EtlRunner = Depends(get_runner),
):
    """Start a run in the background and return its id at once (202).
    If a run of this source is already active, its id is returned instead."""
    _check_source(source, runner)
    run, created = await runner.submit(source, triggered_by=admin.id)
    body = RunAccepted(
        run_id=run.run_id, source=source, status=run.status,
        already_running=not created, results_url=f"/etl/{source}/results",
    )
    return JSONResponse(status_code=202, content=body.model_dump(mode="json"))


@router.get("/{source}/results", response_model=EtlRunOut, dependencies=[Depends(require_admin)])
async def last_result(
    source: str = Source,
    runner: EtlRunner = Depends(get_runner),
    store: Store = Depends(get_store),
):
    """The latest run of this source, finished or not."""
    _check_source(source, runner)
    run: EtlRun | None = await store.last_run(source)
    if run is None:
        raise ApiError(404, "no_runs", f"The '{source}' ETL has not run yet")
    return run


@router.get("/{source}/history", response_model=Page[EtlRunOut], dependencies=[Depends(require_admin)])
async def history(
    source: str = Source,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    runner: EtlRunner = Depends(get_runner),
    store: Store = Depends(get_store),
):
    """All runs of this source, newest first."""
    _check_source(source, runner)
    runs, total = await store.list_runs(source, page, limit)
    return Page(items=runs, page=page, limit=limit, total=total)
