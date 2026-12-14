"""aviationweather.gov METAR JSON to MetarObservation."""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from app.data.models import MetarObservation
from app.etl.transform.common import (
    TransformError,
    as_float,
    as_int,
    epoch_to_utc,
    flight_category,
    parse_ceiling,
    parse_visibility,
)

VALID_CATEGORIES = {"VFR", "MVFR", "IFR", "LIFR"}


def normalize_metar(raw: dict, fetched_at: datetime) -> MetarObservation:
    """One element of the /metar array. Raises TransformError if unusable."""
    icao = raw.get("icaoId")
    if not icao or raw.get("obsTime") is None:
        raise TransformError(f"METAR without station or time: {raw.get('rawOb')!r}")

    visibility_m = parse_visibility(raw.get("visib"))
    ceiling_ft = parse_ceiling(raw.get("clouds"))
    category = raw.get("fltCat")
    if category not in VALID_CATEGORIES:
        category = flight_category(visibility_m, ceiling_ft)

    wind_dir = raw.get("wdir")
    try:
        return MetarObservation(
            icao=icao.upper(),
            obs_time=epoch_to_utc(raw["obsTime"]),
            temp_c=as_float(raw.get("temp")),
            dewpoint_c=as_float(raw.get("dewp")),
            wind_dir_deg=as_int(wind_dir),
            wind_variable=str(wind_dir).upper() == "VRB",
            wind_speed_kt=as_int(raw.get("wspd")),
            wind_gust_kt=as_int(raw.get("wgst")),
            visibility_m=visibility_m,
            ceiling_ft=ceiling_ft,
            altimeter_hpa=as_float(raw.get("altim")),
            weather=raw.get("wxString") or None,
            flight_category=category,
            raw=raw.get("rawOb") or "",
            fetched_at=fetched_at,
        )
    except ValidationError as exc:
        raise TransformError(f"METAR {icao}: {exc.error_count()} invalid fields") from exc


def normalize_metars(
    raws: list[dict], fetched_at: datetime
) -> tuple[list[MetarObservation], list[str]]:
    """Transform a whole response; bad records are reported, not fatal."""
    records, errors = [], []
    for raw in raws:
        try:
            records.append(normalize_metar(raw, fetched_at))
        except TransformError as exc:
            errors.append(str(exc))
        except (TypeError, AttributeError, KeyError) as exc:  # unexpected shape
            errors.append(f"unexpected record shape: {type(exc).__name__}: {exc}")
    return records, errors
