"""/admin: usage statistics and raw stored data for the admin dashboard (C2)."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from app.core.deps import get_store, require_admin
from app.data.store import DATA_KINDS, Store

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

DataKind = Literal["airports", "routes", "metar", "taf", "sigmet"]
assert set(DataKind.__args__) == set(DATA_KINDS)


@router.get("/usage")
async def usage(request: Request):
    """Requests per endpoint and per user, error rates and average latency
    since the API started."""
    return request.app.state.usage.snapshot()


@router.get("/data/{kind}")
async def raw_data(
    kind: DataKind,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    store: Store = Depends(get_store),
):
    """Records as stored by the ETL, newest fetch first."""
    records, total = await store.list_records(kind, page, limit)
    return {
        "kind": kind,
        "items": [r.model_dump(mode="json") for r in records],
        "page": page,
        "limit": limit,
        "total": total,
    }
