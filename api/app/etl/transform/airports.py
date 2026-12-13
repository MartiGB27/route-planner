"""airportmiles.com JSON to Airport and Route.

Only the fields the platform uses are kept: the airport file is ~100 KB.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import ValidationError

from app.data.models import Airport, Route, Runway
from app.etl.transform.common import TransformError, as_float, as_int


def _passengers(block: dict | None) -> tuple[int | None, str | None]:
    if not block:
        return None, None
    return as_int(block.get("count")), block.get("period")


def _country_code(country) -> str | None:
    """The airport file nests the country, the country file gives the code."""
    if isinstance(country, dict):
        return country.get("code")
    return country


def _build_airport(data: dict, passengers: dict | None, fetched_at: datetime) -> Airport:
    iata = data.get("iata")
    if not iata:
        raise TransformError(f"airport without IATA code: {data.get('name')!r}")
    count, period = _passengers(passengers)
    try:
        return Airport(
            iata=iata.upper(),
            icao=(data.get("icao") or None) and data["icao"].upper(),
            name=data.get("name") or iata.upper(),
            city=data.get("city") or data.get("municipality"),
            country_code=_country_code(data.get("country")) or "",
            latitude=data.get("latitude"),
            longitude=data.get("longitude"),
            elevation_m=as_int(data.get("elevationM")),
            size=data.get("size"),
            passengers=count,
            passengers_period=period,
            runways=[
                Runway(
                    ids=r.get("ids", ""),
                    length_m=as_int(r.get("lengthM")),
                    width_m=as_int(r.get("widthM")),
                    surface=r.get("surface"),
                    lighted=r.get("lighted"),
                )
                for r in data.get("runways") or []
            ],
            fetched_at=fetched_at,
        )
    except ValidationError as exc:
        raise TransformError(f"airport {iata}: {exc.error_count()} invalid fields") from exc


def normalize_airport(raw: dict, fetched_at: datetime) -> Airport:
    """Response of /airports/{iata}.json."""
    data = raw.get("airport")
    if not isinstance(data, dict):
        raise TransformError("airport response without an 'airport' object")
    return _build_airport(data, raw.get("passengers"), fetched_at)


def normalize_country_airports(
    raw: dict, fetched_at: datetime
) -> tuple[list[Airport], list[str]]:
    """Response of /countries/{slug}.json: lighter entries, no runways."""
    records, errors = [], []
    for entry in raw.get("airports") or []:
        try:
            records.append(_build_airport(entry, entry.get("passengers"), fetched_at))
        except TransformError as exc:
            errors.append(str(exc))
        except (TypeError, AttributeError, KeyError) as exc:  # unexpected shape
            errors.append(f"unexpected record shape: {type(exc).__name__}: {exc}")
    return records, errors


def normalize_route(raw: dict, fetched_at: datetime) -> Route:
    """Response of /routes/{origin}-{dest}.json."""
    origin = (raw.get("from") or {}).get("iata")
    dest = (raw.get("to") or {}).get("iata")
    distance = raw.get("distance") or {}
    if not origin or not dest or distance.get("km") is None:
        raise TransformError(f"route without endpoints or distance: {raw.get('key')!r}")
    try:
        return Route(
            origin=origin.upper(),
            dest=dest.upper(),
            distance_km=distance["km"],
            distance_nm=as_float(distance.get("nm")),
            great_circle_km=as_float(distance.get("greatCircleKm")),
            flight_time_min=as_int((raw.get("flightTime") or {}).get("estimateMin")),
            co2_kg_per_passenger=as_float((raw.get("co2") or {}).get("kgPerPassenger")),
            fetched_at=fetched_at,
        )
    except ValidationError as exc:
        raise TransformError(f"route {origin}-{dest}: {exc.error_count()} invalid fields") from exc
