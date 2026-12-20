"""Analytics over the stored data. Nothing here calls an external API:
every answer comes from the database, so it keeps working (with stale
flags) when a source is down, and the load test never touches the sources.

Every response carries a data_quality block: for each piece of data used,
its time, its age and whether it is stale, plus what is missing.
"""

from __future__ import annotations

import math
import statistics
from collections import Counter, defaultdict
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from app.analytics import geo
from app.analytics.risk import (
    DECISIONS,
    RANK,
    rate_metar,
    rate_sigmets,
    rate_taf_at,
    route_decision,
    worst,
)
from app.core.errors import ApiError
from app.data.models import Airport, MetarObservation, Route
from app.data.store import Store
from app.etl.config import EtlSettings

BAD_CATEGORIES = {"IFR", "LIFR"}
# Up to this far ahead the latest observation still describes the departure;
# later, the forecast (TAF) at the departure time is used instead.
NEAR_TERM = timedelta(hours=1)
# Planning for a departure that is already this far in the past makes no sense.
PAST_LIMIT = timedelta(hours=1)
# TAFs are issued every 6 hours (00, 06, 12 and 18 UTC, or an hour earlier).
TAF_ISSUE_EVERY = timedelta(hours=6)
CATEGORIES = ("VFR", "MVFR", "IFR", "LIFR")
METAR_GAP = timedelta(minutes=90)  # Spanish airports report every 30 min
MAX_RANGE = timedelta(days=31)


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def minutes(delta: timedelta) -> int:
    return round(delta.total_seconds() / 60)


class DataQuality:
    """Collects freshness and gaps while an answer is built."""

    def __init__(self, now: datetime) -> None:
        self.now = now
        self.items: list[dict] = []
        self.missing: list[str] = []

    def add(self, source: str, about: str, at: datetime | None, max_age: timedelta) -> None:
        if at is None:
            self.missing.append(f"{source}: no data for {about}")
            return
        age = self.now - at
        self.items.append({
            "source": source, "about": about, "time": at,
            "age_minutes": minutes(age), "stale": age > max_age,
        })

    def result(self) -> dict:
        return {
            "complete": not self.missing,
            "stale": any(i["stale"] for i in self.items),
            "items": self.items,
            "missing": self.missing,
        }


def _risk(result) -> dict:
    return {"level": result.level, "reasons": result.reasons, "basis": result.basis}


def _airport_brief(a: Airport) -> dict:
    return {"iata": a.iata, "icao": a.icao, "name": a.name, "city": a.city,
            "latitude": a.latitude, "longitude": a.longitude, "size": a.size}


def pearson(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3:
        return None
    try:
        return round(statistics.correlation(xs, ys), 3)
    except statistics.StatisticsError:  # one of the series is constant
        return None


class AnalyticsService:
    def __init__(self, store: Store, settings: EtlSettings, clock: Callable[[], datetime] = utcnow):
        self.store = store
        self.settings = settings
        self.clock = clock

    # --- shared pieces --------------------------------------------------------------

    @property
    def metar_max_age(self) -> timedelta:
        return timedelta(minutes=self.settings.stale_after_min)

    @property
    def taf_max_age(self) -> timedelta:
        # TAFs are issued every 6 hours, so a current TAF can be up to 6 h old
        # plus the time until the ETL fetches the next one: only beyond that
        # (and one hour of margin) is a newer one surely missing.
        return TAF_ISSUE_EVERY + timedelta(minutes=self.settings.etl_taf_interval_min) + timedelta(hours=1)

    @property
    def airport_max_age(self) -> timedelta:
        return timedelta(hours=2 * self.settings.etl_airports_interval_h)

    async def airport(self, iata: str) -> Airport:
        airport = await self.store.get_airport(iata)
        if airport is None:
            raise ApiError(404, "airport_not_found", f"Airport {iata.upper()} is not in the database",
                           details={"hint": "only airports loaded by the 'airports' ETL are known"})
        return airport

    async def route(self, a: Airport, b: Airport, known: dict[str, Route] | None = None) -> tuple[dict, Route | None]:
        """Stored route data, or an estimate from the coordinates. `known` are the
        routes from `a` already loaded (to avoid one query per destination)."""
        stored = known.get(b.iata) if known is not None else await self.store.get_route(a.iata, b.iata)
        if stored:
            return {"distance_km": stored.distance_km, "flight_time_min": stored.flight_time_min
                    or geo.estimated_flight_minutes(stored.distance_km),
                    "co2_kg_per_passenger": stored.co2_kg_per_passenger, "source": "airportmiles"}, stored
        km = geo.haversine_km(a.latitude, a.longitude, b.latitude, b.longitude)
        return {"distance_km": round(km, 1), "flight_time_min": geo.estimated_flight_minutes(km),
                "co2_kg_per_passenger": None, "source": "estimated"}, None

    async def _sigmets_crossing(self, a: Airport, b: Airport, at: datetime):
        points = geo.route_points(a.latitude, a.longitude, b.latitude, b.longitude)
        active = await self.store.active_sigmets(at, self.settings.firs)
        return [s for s in active if geo.sigmet_covers(s, points)]

    # --- 0. airports to choose from ------------------------------------------------------

    async def airport_list(self, country_code: str, weather_only: bool) -> dict:
        """Stored airports of a country. 'weather' marks the ones the weather ETLs
        follow (ETL_AIRPORTS): only those can be rated."""
        followed = set(self.settings.airports)
        size_rank = {"large": 0, "medium": 1, "small": 2}
        items = []
        for a in await self.store.list_airports(country_code):
            weather = a.iata in followed and bool(a.icao)
            if weather_only and not weather:
                continue
            items.append({**_airport_brief(a), "country_code": a.country_code,
                          "passengers": a.passengers, "weather": weather})
        items.sort(key=lambda i: (not i["weather"], size_rank.get(i["size"] or "", 3), i["city"] or i["name"]))
        return {
            "country_code": country_code.upper(),
            "total": len(items),
            "with_weather": sum(1 for i in items if i["weather"]),
            "items": items,
        }

    # --- 1. route briefing (airports + route + METAR + TAF + SIGMET) ---------------

    async def route_briefing(self, origin: str, dest: str, departure_at: datetime | None) -> dict:
        now = self.clock()
        departure = departure_at or now
        if departure < now - PAST_LIMIT:
            raise ApiError(400, "departure_in_past", "The departure time is in the past")
        a, b = await self.airport(origin), await self.airport(dest)
        if a.iata == b.iata:
            raise ApiError(400, "same_airport", "Origin and destination must be different")
        quality = DataQuality(now)
        route, stored_route = await self.route(a, b)
        arrival = departure + timedelta(minutes=route["flight_time_min"])

        metar = await self.store.latest_metar(a.icao) if a.icao else None
        tafs_by_icao = await self.store.latest_tafs([i for i in (a.icao, b.icao) if i])
        origin_taf = tafs_by_icao.get(a.icao) if a.icao else None
        dest_taf = tafs_by_icao.get(b.icao) if b.icao else None

        # Origin: the observation for a departure now, the forecast for a later one.
        # A missing or too old observation falls back to the forecast.
        origin_source = "observation"
        origin_risk = rate_metar(metar, now, self.metar_max_age)
        if departure - now > NEAR_TERM or origin_risk.level == "unknown":
            forecast_risk = rate_taf_at(origin_taf, departure)
            if departure - now > NEAR_TERM or forecast_risk.level != "unknown":
                origin_source, origin_risk = "forecast", forecast_risk
        dest_risk = rate_taf_at(dest_taf, arrival)
        crossing = await self._sigmets_crossing(a, b, departure)
        enroute_risk = rate_sigmets(crossing)

        tafs = [t for t in (origin_taf, dest_taf) if t]
        forecast_until = min(t.valid_to for t in tafs) if tafs else None
        beyond_forecast = (
            (dest_taf is not None and arrival >= dest_taf.valid_to)
            or (origin_source == "forecast" and origin_taf is not None and departure >= origin_taf.valid_to)
        )

        quality.add("airportmiles", f"airports {a.iata}, {b.iata}", min(a.fetched_at, b.fetched_at), self.airport_max_age)
        if stored_route:
            quality.add("airportmiles", f"route {a.iata}-{b.iata}", stored_route.fetched_at, self.airport_max_age)
        if origin_source == "observation":
            quality.add("aviationweather", f"METAR {a.icao}", metar.obs_time if metar else None, self.metar_max_age)
        else:
            quality.add("aviationweather", f"TAF {a.icao}", origin_taf.issue_time if origin_taf else None, self.taf_max_age)
        quality.add("aviationweather", f"TAF {b.icao}", dest_taf.issue_time if dest_taf else None, self.taf_max_age)

        decision = route_decision(origin_risk, dest_risk, enroute_risk, beyond_forecast)
        origin_conditions = origin_risk.conditions
        return {
            "origin": _airport_brief(a),
            "destination": _airport_brief(b),
            "route": route,
            "departure_at": departure,
            "arrival_at": arrival,
            "forecast_until": forecast_until,
            "origin_at_departure": {
                "risk": _risk(origin_risk),
                "source": origin_source,
                "raw_metar": metar.raw if metar and origin_source == "observation" else None,
                "raw_taf": origin_taf.raw if origin_taf and origin_source == "forecast" else None,
                "flight_category": origin_conditions.flight_category if origin_conditions else None,
            },
            "destination_at_arrival": {"risk": _risk(dest_risk), "raw_taf": dest_taf.raw if dest_taf else None},
            "en_route": {"risk": _risk(enroute_risk), "sigmets": len(crossing)},
            "overall_level": worst(origin_risk.level, dest_risk.level, enroute_risk.level),
            "decision": decision,
            "decision_text": DECISIONS[decision],
            "data_quality": quality.result(),
        }

    # --- 2. alternatives (country airports + distance + TAF/METAR) -------------------

    async def route_alternatives(self, origin: str, dest: str, departure_at: datetime | None,
                                 limit: int, max_distance_km: float) -> dict:
        now = self.clock()
        departure = departure_at or now
        a, b = await self.airport(origin), await self.airport(dest)
        quality = DataQuality(now)
        nearby = [
            (c, km) for c in await self.store.list_airports(b.country_code)
            if c.iata not in (a.iata, b.iata) and c.icao and c.size in ("large", "medium")
            and (km := geo.haversine_km(b.latitude, b.longitude, c.latitude, c.longitude)) <= max_distance_km
        ]
        # Three round trips for all candidates instead of three per candidate.
        icaos = [c.icao for c, _ in nearby]
        tafs, metars = await self.store.latest_tafs(icaos), await self.store.latest_metars(icaos)
        routes = await self.store.routes_from(a.iata)
        candidates = []
        for c, km_to_dest in nearby:
            route, _ = await self.route(a, c, known=routes)
            arrival = departure + timedelta(minutes=route["flight_time_min"])
            taf = tafs.get(c.icao)
            risk = rate_taf_at(taf, arrival)
            if risk.level == "unknown":
                # No forecast: the latest observation only stands in for an arrival soon.
                if arrival - now > NEAR_TERM:
                    continue
                metar = metars.get(c.icao)
                risk = rate_metar(metar, now, self.metar_max_age)
                if metar is None or risk.level == "unknown":
                    continue  # no usable weather: cannot be recommended
                quality.add("aviationweather", f"METAR {c.icao}", metar.obs_time, self.metar_max_age)
            else:
                quality.add("aviationweather", f"TAF {c.icao}", taf.issue_time, self.taf_max_age)
            candidates.append({
                "airport": _airport_brief(c),
                "distance_to_destination_km": round(km_to_dest, 1),
                "route_from_origin": route,
                "arrival_at": arrival,
                "risk": _risk(risk),
            })
        candidates.sort(key=lambda x: (RANK[x["risk"]["level"]], x["distance_to_destination_km"]))
        usable = [c for c in candidates if c["risk"]["level"] in ("ok", "caution")]
        return {
            "origin": a.iata,
            "destination": b.iata,
            "departure_at": departure,
            "max_distance_km": max_distance_km,
            "alternatives": usable[:limit],
            "rejected": [{"iata": c["airport"]["iata"], "level": c["risk"]["level"]}
                         for c in candidates if c not in usable],
            "data_quality": quality.result(),
        }

    # --- 3. country overview (airport size from airportmiles x METAR category) -------

    async def country_overview(self, country_code: str) -> dict:
        now = self.clock()
        quality = DataQuality(now)
        airports = await self.store.list_airports(country_code)
        if not airports:
            raise ApiError(404, "country_not_found", f"No airports stored for country {country_code.upper()}")
        by_size: dict[str, Counter] = defaultdict(Counter)
        rows = []
        # One aggregation for every airport instead of one query per airport.
        metars = await self.store.latest_metars([a.icao for a in airports if a.icao])
        for a in airports:
            metar = metars.get(a.icao) if a.icao else None
            if metar is None:
                continue
            fresh = now - metar.obs_time <= self.metar_max_age
            quality.add("aviationweather", f"METAR {a.icao}", metar.obs_time, self.metar_max_age)
            if fresh:
                by_size[a.size or "unknown"][metar.flight_category or "unknown"] += 1
            rows.append({"iata": a.iata, "size": a.size, "flight_category": metar.flight_category,
                         "risk_level": rate_metar(metar, now, self.metar_max_age).level,
                         "observed_at": metar.obs_time, "fresh": fresh})
        counted = sum(sum(c.values()) for c in by_size.values())
        bad = sum(c[k] for c in by_size.values() for k in BAD_CATEGORIES)
        return {
            "country_code": country_code.upper(),
            "airports_stored": len(airports),
            "airports_with_fresh_weather": counted,
            "ifr_or_worse_share": round(bad / counted, 3) if counted else None,
            "by_size": {size: {cat: counts.get(cat, 0) for cat in CATEGORIES} for size, counts in sorted(by_size.items())},
            "airports": sorted(rows, key=lambda r: r["iata"]),
            "data_quality": quality.result(),
        }

    # --- 4. weather trend of one airport (METAR series) -------------------------------

    def _check_range(self, start: datetime | None, end: datetime | None, default_days: int = 1):
        now = self.clock()
        end = end or now
        start = start or end - timedelta(days=default_days)
        if start >= end:
            raise ApiError(400, "invalid_range", "'from' must be earlier than 'to'")
        if end - start > MAX_RANGE:
            raise ApiError(400, "range_too_long", f"The range can be at most {MAX_RANGE.days} days")
        return start, end

    async def weather_trend(self, iata: str, start: datetime | None, end: datetime | None) -> dict:
        start, end = self._check_range(start, end)
        airport = await self.airport(iata)
        series: list[MetarObservation] = await self.store.metar_series(airport.icao, start, end) if airport.icao else []
        quality = DataQuality(self.clock())

        gaps = []
        previous = start
        for m in series:
            if m.obs_time - previous > METAR_GAP:
                gaps.append({"from": previous, "to": m.obs_time})
            previous = m.obs_time
        if end - previous > METAR_GAP and previous < self.clock():
            gaps.append({"from": previous, "to": min(end, self.clock())})
        quality.missing += [f"aviationweather: no METAR from {g['from'].isoformat()} to {g['to'].isoformat()}" for g in gaps]
        if series:
            quality.add("aviationweather", f"METAR {airport.icao}", series[-1].obs_time, self.metar_max_age)

        def stats(values):
            values = [v for v in values if v is not None]
            return {"min": min(values), "max": max(values), "avg": round(statistics.fmean(values), 1)} if values else None

        return {
            "airport": _airport_brief(airport),
            "from": start,
            "to": end,
            "observations": len(series),
            "summary": {
                "wind_speed_kt": stats(m.wind_speed_kt for m in series),
                "wind_gust_kt": stats(m.wind_gust_kt for m in series),
                "temperature_c": stats(m.temp_c for m in series),
                "visibility_m": stats(m.visibility_m for m in series),
                "flight_categories": dict(Counter(m.flight_category or "unknown" for m in series)),
            },
            "points": [{
                "time": m.obs_time, "wind_speed_kt": m.wind_speed_kt, "wind_gust_kt": m.wind_gust_kt,
                "temperature_c": m.temp_c, "visibility_m": m.visibility_m, "ceiling_ft": m.ceiling_ft,
                "flight_category": m.flight_category,
            } for m in series],
            "gaps": gaps,
            "data_quality": quality.result(),
        }

    # --- 5. ranking: passengers (airportmiles) vs bad weather (METAR) -------------------

    async def airport_ranking(self, country_code: str, start: datetime | None, end: datetime | None,
                              sort: str, page: int, limit: int, min_observations: int = 6) -> dict:
        start, end = self._check_range(start, end, default_days=7)
        quality = DataQuality(self.clock())
        rows = []
        for a in await self.store.list_airports(country_code):
            if not a.icao:
                continue
            series = await self.store.metar_series(a.icao, start, end)
            if len(series) < min_observations:
                if a.iata in self.settings.airports:
                    quality.missing.append(f"aviationweather: under {min_observations} METARs for {a.icao}")
                continue
            gusts = [m.wind_gust_kt or m.wind_speed_kt or 0 for m in series]
            bad = sum(1 for m in series if m.flight_category in BAD_CATEGORIES)
            rows.append({
                "iata": a.iata, "name": a.name, "size": a.size,
                "passengers": a.passengers, "passengers_period": a.passengers_period,
                "observations": len(series),
                "bad_weather_share": round(bad / len(series), 3),
                "avg_wind_kt": round(statistics.fmean(m.wind_speed_kt or 0 for m in series), 1),
                "max_gust_kt": max(gusts),
            })
        with_passengers = [r for r in rows if r["passengers"]]
        correlation = pearson([math.log10(r["passengers"]) for r in with_passengers],
                              [r["bad_weather_share"] for r in with_passengers])
        rows.sort(key=lambda r: (r[sort] is None, -(r[sort] or 0)))
        first = (page - 1) * limit
        return {
            "country_code": country_code.upper(),
            "from": start,
            "to": end,
            "sort": sort,
            "correlation_passengers_bad_weather": correlation,
            "items": rows[first:first + limit],
            "page": page,
            "limit": limit,
            "total": len(rows),
            "data_quality": quality.result(),
        }

    # --- 6. active SIGMETs and the airports under them ----------------------------------

    async def active_sigmets(self, at: datetime | None, page: int, limit: int) -> dict:
        at = at or self.clock()
        sigmets = await self.store.active_sigmets(at, self.settings.firs)
        airports = [a for a in await self.store.list_airports() if a.iata in self.settings.airports]
        rows = []
        for s in sorted(sigmets, key=lambda s: s.valid_from):
            under = [a.iata for a in airports if geo.sigmet_covers(s, [(a.latitude, a.longitude)])]
            rows.append({
                "fir_id": s.fir_id, "fir_name": s.fir_name, "series_id": s.series_id,
                "hazard": s.hazard, "qualifier": s.qualifier,
                "valid_from": s.valid_from, "valid_to": s.valid_to,
                "base_ft": s.base_ft, "top_ft": s.top_ft,
                "movement": " ".join(str(v) for v in (s.movement_dir, s.movement_speed_kt and f"{s.movement_speed_kt} kt") if v) or None,
                "airports_under": under,
                "raw": s.raw,
            })
        first = (page - 1) * limit
        status = await self.store.get_status("sigmet")
        quality = DataQuality(self.clock())
        quality.add("aviationweather", "SIGMET feed", status.last_success_at if status else None,
                    timedelta(minutes=2 * self.settings.etl_sigmet_interval_min))
        return {
            "at": at,
            "firs": self.settings.firs,
            "items": rows[first:first + limit],
            "page": page,
            "limit": limit,
            "total": len(rows),
            "data_quality": quality.result(),
        }
