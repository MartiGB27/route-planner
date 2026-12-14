"""Small geometry helpers: distances, points along a route, SIGMET areas."""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence

from app.data.models import Coordinate, Sigmet

EARTH_RADIUS_KM = 6371.0088


def haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in kilometres."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * EARTH_RADIUS_KM * math.asin(math.sqrt(a))


def route_points(lat1: float, lon1: float, lat2: float, lon2: float, samples: int = 24) -> list[tuple[float, float]]:
    """Evenly spaced points from origin to destination, ends included.
    A straight line in latitude/longitude is close enough at the scale of a
    country and of a SIGMET area."""
    return [
        (lat1 + (lat2 - lat1) * i / samples, lon1 + (lon2 - lon1) * i / samples)
        for i in range(samples + 1)
    ]


def point_in_polygon(lat: float, lon: float, polygon: Sequence[Coordinate]) -> bool:
    """Ray casting. The polygon may be closed (last point = first) or not."""
    inside = False
    n = len(polygon)
    if n < 3:
        return False
    j = n - 1
    for i in range(n):
        yi, xi = polygon[i].lat, polygon[i].lon
        yj, xj = polygon[j].lat, polygon[j].lon
        if (yi > lat) != (yj > lat):
            x_cross = xi + (lat - yi) * (xj - xi) / (yj - yi)
            if lon < x_cross:
                inside = not inside
        j = i
    return inside


def sigmet_covers(sigmet: Sigmet, points: Iterable[tuple[float, float]]) -> bool:
    """True if any of the points falls inside any polygon of the SIGMET."""
    points = list(points)
    return any(
        point_in_polygon(lat, lon, polygon)
        for polygon in sigmet.polygons
        for lat, lon in points
    )


def estimated_flight_minutes(distance_km: float) -> int:
    """Rough block time when the source has no estimate: cruise ~780 km/h
    plus ~25 minutes for taxi, climb and descent."""
    return round(distance_km / 780 * 60 + 25)
