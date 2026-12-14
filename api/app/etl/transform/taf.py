"""aviationweather.gov TAF JSON to TafForecast."""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from app.data.models import TafForecast, TafPeriod
from app.etl.transform.common import (
    TransformError,
    as_int,
    epoch_to_utc,
    flight_category,
    iso_to_utc,
    parse_ceiling,
    parse_visibility,
)

CHANGE_TYPES = {"FM", "BECMG", "TEMPO", "PROB"}


def normalize_period(raw: dict) -> TafPeriod:
    """One element of fcsts."""
    if raw.get("timeFrom") is None or raw.get("timeTo") is None:
        raise TransformError("TAF period without time range")

    visibility_m = parse_visibility(raw.get("visib"))
    ceiling_ft = parse_ceiling(raw.get("clouds"))
    vertical_visibility = as_int(raw.get("vertVis"))
    if vertical_visibility is not None:  # obscured sky (OVX / VV) counts as ceiling
        ceiling_ft = min(c for c in (ceiling_ft, vertical_visibility) if c is not None)

    change = raw.get("fcstChange")
    wind_dir = raw.get("wdir")
    return TafPeriod(
        time_from=epoch_to_utc(raw["timeFrom"]),
        time_to=epoch_to_utc(raw["timeTo"]),
        change=change if change in CHANGE_TYPES else "BASE",
        probability=as_int(raw.get("probability")),
        wind_dir_deg=as_int(wind_dir),
        wind_variable=str(wind_dir).upper() == "VRB",
        wind_speed_kt=as_int(raw.get("wspd")),
        wind_gust_kt=as_int(raw.get("wgst")),
        visibility_m=visibility_m,
        ceiling_ft=ceiling_ft,
        weather=raw.get("wxString") or None,
        flight_category=flight_category(visibility_m, ceiling_ft),
    )


def normalize_taf(raw: dict, fetched_at: datetime) -> TafForecast:
    """One element of the /taf array. Raises TransformError if unusable."""
    icao = raw.get("icaoId")
    if not icao or not raw.get("issueTime"):
        raise TransformError(f"TAF without station or issue time: {raw.get('rawTAF')!r}")
    try:
        return TafForecast(
            icao=icao.upper(),
            issue_time=iso_to_utc(raw["issueTime"]),
            valid_from=epoch_to_utc(raw.get("validTimeFrom")),
            valid_to=epoch_to_utc(raw.get("validTimeTo")),
            raw=raw.get("rawTAF") or "",
            periods=[normalize_period(p) for p in raw.get("fcsts") or []],
            fetched_at=fetched_at,
        )
    except ValidationError as exc:
        raise TransformError(f"TAF {icao}: {exc.error_count()} invalid fields") from exc


def normalize_tafs(raws: list[dict], fetched_at: datetime) -> tuple[list[TafForecast], list[str]]:
    """Transform a whole response; bad records are reported, not fatal."""
    records, errors = [], []
    for raw in raws:
        try:
            records.append(normalize_taf(raw, fetched_at))
        except TransformError as exc:
            errors.append(str(exc))
        except (TypeError, AttributeError, KeyError) as exc:  # unexpected shape
            errors.append(f"unexpected record shape: {type(exc).__name__}: {exc}")
    return records, errors
