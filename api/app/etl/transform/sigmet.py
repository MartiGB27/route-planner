"""aviationweather.gov SIGMET JSON to Sigmet.

The feed is global (it ignores ids=), so the ETL keeps only the flight
information regions it cares about with filter_by_firs().
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from pydantic import ValidationError

from app.data.models import Coordinate, Sigmet
from app.etl.transform.common import (
    TransformError,
    as_float,
    as_int,
    epoch_to_utc,
    iso_to_utc,
)


def _point(raw) -> Coordinate | None:
    if not isinstance(raw, dict):
        return None
    lat, lon = as_float(raw.get("lat")), as_float(raw.get("lon"))
    return Coordinate(lat=lat, lon=lon) if lat is not None and lon is not None else None


def _polygons(raw_coords) -> list[list[Coordinate]]:
    """coords is a list of points, or a list of polygons (lists of points)
    when the area crosses the 180th meridian."""
    if not isinstance(raw_coords, list) or not raw_coords:
        return []
    rings = raw_coords if isinstance(raw_coords[0], list) else [raw_coords]
    polygons = []
    for ring in rings:
        points = [p for p in map(_point, ring if isinstance(ring, list) else []) if p]
        if points:
            polygons.append(points)
    return polygons


def _text(value) -> str | None:
    """Empty strings and '-' mean 'not given'."""
    value = (str(value).strip() if value is not None else "")
    return None if value in ("", "-") else value


def normalize_sigmet(raw: dict, fetched_at: datetime) -> Sigmet:
    """One element of the /sigmet array. Raises TransformError if unusable."""
    fir_id = raw.get("firId")
    if not fir_id or raw.get("validTimeFrom") is None or raw.get("validTimeTo") is None:
        raise TransformError(f"SIGMET without FIR or validity: {raw.get('seriesId')!r}")
    try:
        return Sigmet(
            fir_id=fir_id.upper(),
            fir_name=_text(raw.get("firName")),
            issuer_icao=_text(raw.get("icaoId")),
            series_id=_text(raw.get("seriesId")) or "?",
            sigmet_type=_text(raw.get("sigmetType")),
            hazard=_text(raw.get("hazard")) or "UNK",
            qualifier=_text(raw.get("qualifier")),
            issue_time=iso_to_utc(raw["issueTime"]) if raw.get("issueTime") else None,
            valid_from=epoch_to_utc(raw["validTimeFrom"]),
            valid_to=epoch_to_utc(raw["validTimeTo"]),
            base_ft=as_int(raw.get("base")),
            top_ft=as_int(raw.get("top")),
            geometry=_text(raw.get("geom")),
            polygons=_polygons(raw.get("coords")),
            movement_dir=_text(raw.get("dir")),
            movement_speed_kt=as_int(_text(raw.get("spd"))),
            change=_text(raw.get("chng")),
            raw=raw.get("rawSigmet") or "",
            fetched_at=fetched_at,
        )
    except ValidationError as exc:
        raise TransformError(f"SIGMET {fir_id}: {exc.error_count()} invalid fields") from exc


def normalize_sigmets(
    raws: list[dict], fetched_at: datetime, firs: Iterable[str] | None = None
) -> tuple[list[Sigmet], list[str]]:
    """Transform the feed, keeping only `firs` when given.

    Filtering happens before the transform, so problems in SIGMETs from
    the rest of the world do not count as errors of our ETL.
    """
    wanted = {f.upper() for f in firs} if firs else None
    records, errors = [], []
    for raw in raws:
        if wanted is not None and str(raw.get("firId", "")).upper() not in wanted:
            continue
        try:
            records.append(normalize_sigmet(raw, fetched_at))
        except TransformError as exc:
            errors.append(str(exc))
        except (TypeError, AttributeError, KeyError) as exc:  # unexpected shape
            errors.append(f"unexpected record shape: {type(exc).__name__}: {exc}")
    return records, errors


def filter_by_firs(sigmets: Iterable[Sigmet], firs: Iterable[str]) -> list[Sigmet]:
    """Keep already-normalized SIGMETs of the given flight information regions."""
    wanted = {f.upper() for f in firs}
    return [s for s in sigmets if s.fir_id in wanted]
