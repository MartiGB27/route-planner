"""Helpers shared by the transformations (METAR, TAF)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

METERS_PER_STATUTE_MILE = 1609.344
# aviationweather.gov reports visibility in statute miles; "6+" means 6 or more.
UNLIMITED_VISIBILITY_M = 10_000
CEILING_COVERS = {"BKN", "OVC", "OVX", "VV"}


class TransformError(ValueError):
    """A raw record that cannot be turned into a domain record."""


def epoch_to_utc(value: Any) -> datetime:
    """Epoch seconds (int, float or numeric string) to an aware UTC datetime."""
    try:
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    except (TypeError, ValueError, OverflowError) as exc:
        raise TransformError(f"invalid epoch time: {value!r}") from exc


def iso_to_utc(value: str) -> datetime:
    """ISO 8601 string, with or without Z, to an aware UTC datetime."""
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, ValueError) as exc:
        raise TransformError(f"invalid ISO time: {value!r}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def parse_visibility(value: Any) -> int | None:
    """Visibility in statute miles ("6+", "10+", 3, "1.5", "1/2") to meters."""
    if value is None or value == "":
        return None
    text = str(value).strip()
    if text.endswith("+"):
        return UNLIMITED_VISIBILITY_M
    try:
        if "/" in text:
            whole, _, fraction = text.rpartition(" ")
            num, den = fraction.split("/")
            miles = float(whole or 0) + float(num) / float(den)
        else:
            miles = float(text)
    except (ValueError, ZeroDivisionError) as exc:
        raise TransformError(f"invalid visibility: {value!r}") from exc
    return min(round(miles * METERS_PER_STATUTE_MILE), UNLIMITED_VISIBILITY_M)


def parse_ceiling(clouds: list[dict] | None) -> int | None:
    """Lowest broken, overcast or vertical-visibility layer, in feet."""
    bases = [
        layer.get("base")
        for layer in clouds or []
        if layer.get("cover") in CEILING_COVERS and layer.get("base") is not None
    ]
    return min(bases) if bases else None


def flight_category(visibility_m: int | None, ceiling_ft: int | None) -> str | None:
    """FAA flight category from visibility and ceiling (worst of the two)."""
    if visibility_m is None and ceiling_ft is None:
        return None
    vis_sm = None if visibility_m is None else visibility_m / METERS_PER_STATUTE_MILE

    def worse(ceiling_limit: int, vis_limit: float) -> bool:
        return (ceiling_ft is not None and ceiling_ft < ceiling_limit) or (
            vis_sm is not None and vis_sm < vis_limit
        )

    if worse(500, 1):
        return "LIFR"
    if worse(1000, 3):
        return "IFR"
    if worse(3001, 5):  # MVFR: ceiling 1000-3000 ft or visibility 3-5 SM
        return "MVFR"
    return "VFR"


def as_int(value: Any) -> int | None:
    """Numeric value to int; None for missing or non-numeric (like 'VRB')."""
    try:
        return None if value is None else int(round(float(value)))
    except (TypeError, ValueError):
        return None


def as_float(value: Any) -> float | None:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None
