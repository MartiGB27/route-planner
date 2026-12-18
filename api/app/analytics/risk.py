"""Weather risk engine: rates an airport, a forecast or a route as
ok, caution or severe (or unknown when there is no data).

The thresholds are a planning aid for this project, not operational aviation
criteria. They are kept in one place so the report can quote them:

| Level   | Any of                                                             |
|---------|--------------------------------------------------------------------|
| severe  | LIFR, thunderstorm, freezing rain or drizzle, hail, funnel cloud,  |
|         | volcanic ash, squall, wind or gusts >= 35 kt                       |
| caution | IFR, snow, fog, freezing fog, small hail, wind or gusts >= 25 kt,  |
|         | a SIGMET over the route                                            |
| ok      | none of the above                                                  |

TEMPO and PROB periods of a TAF overlay the base forecast. An overlay with a
probability under 40 % counts one level lower (severe becomes caution).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta

from app.data.models import MetarObservation, Sigmet, TafForecast, TafPeriod
from app.etl.transform.common import flight_category

LEVELS = ("unknown", "ok", "caution", "severe")
RANK = {level: i for i, level in enumerate(LEVELS)}

SEVERE_GUST_KT = 35
CAUTION_GUST_KT = 25
LIKELY_PROBABILITY = 40

# Checked in this order; a code found as part of a longer one is skipped
# (FZFG is freezing fog, not also plain fog).
SEVERE_WEATHER = {
    "TS": "thunderstorm", "FZRA": "freezing rain", "FZDZ": "freezing drizzle",
    "GR": "hail", "FC": "funnel cloud", "VA": "volcanic ash", "SQ": "squall",
}
CAUTION_WEATHER = {"FZFG": "freezing fog", "SN": "snow", "FG": "fog", "GS": "small hail"}


def worst(*levels: str) -> str:
    known = [level for level in levels if level != "unknown"]
    return max(known, key=RANK.__getitem__) if known else "unknown"


@dataclass(frozen=True)
class Conditions:
    flight_category: str | None = None
    wind_speed_kt: int | None = None
    wind_gust_kt: int | None = None
    visibility_m: int | None = None
    ceiling_ft: int | None = None
    weather: str | None = None

    @property
    def empty(self) -> bool:
        return all(v is None for v in (self.flight_category, self.wind_speed_kt,
                                       self.wind_gust_kt, self.weather))


@dataclass
class RiskResult:
    level: str
    reasons: list[str] = field(default_factory=list)
    conditions: Conditions | None = None
    basis: str | None = None  # what the rating was made from


def _weather_codes(weather: str | None, table: dict[str, str]) -> list[str]:
    if not weather:
        return []
    tokens = [t.lstrip("+-") for t in weather.split()]
    found: list[str] = []
    for code, name in table.items():
        for token in tokens:
            if code in token and not any(code in f and code != f for f in found):
                found.append(code)
                break
    return [table[code] for code in found]


def rate_conditions(c: Conditions) -> RiskResult:
    if c.empty:
        return RiskResult("unknown", ["no weather data"], c)
    severe: list[str] = []
    caution: list[str] = []

    if c.flight_category == "LIFR":
        severe.append("LIFR: ceiling under 500 ft or visibility under 1 statute mile")
    elif c.flight_category == "IFR":
        caution.append("IFR: ceiling under 1000 ft or visibility under 3 statute miles")

    wind = max(v for v in (c.wind_speed_kt, c.wind_gust_kt, 0) if v is not None)
    if wind >= SEVERE_GUST_KT:
        severe.append(f"wind or gusts of {wind} kt (>= {SEVERE_GUST_KT})")
    elif wind >= CAUTION_GUST_KT:
        caution.append(f"wind or gusts of {wind} kt (>= {CAUTION_GUST_KT})")

    severe += _weather_codes(c.weather, SEVERE_WEATHER)
    caution += [w for w in _weather_codes(c.weather, CAUTION_WEATHER) if w not in severe]

    if severe:
        return RiskResult("severe", severe + caution, c)
    if caution:
        return RiskResult("caution", caution, c)
    return RiskResult("ok", [], c)


# --- observations ---------------------------------------------------------------

def metar_conditions(m: MetarObservation) -> Conditions:
    return Conditions(m.flight_category, m.wind_speed_kt, m.wind_gust_kt,
                      m.visibility_m, m.ceiling_ft, m.weather)


def rate_metar(m: MetarObservation | None, now: datetime | None = None,
               max_age: timedelta | None = None) -> RiskResult:
    """Rate an observation. With now and max_age, an observation older than
    max_age is not rated: old weather is not the weather now."""
    if m is None:
        return RiskResult("unknown", ["no METAR stored for this airport"])
    basis = f"METAR {m.icao} observed {m.obs_time.isoformat()}"
    if now is not None and max_age is not None and now - m.obs_time > max_age:
        age = round((now - m.obs_time).total_seconds() / 60)
        limit = round(max_age.total_seconds() / 60)
        return RiskResult("unknown", [f"the latest METAR is {age} min old (limit {limit} min): too old to rate"],
                          basis=basis)
    result = rate_conditions(metar_conditions(m))
    result.basis = basis
    return result


# --- forecasts --------------------------------------------------------------------

def _period_conditions(p: TafPeriod) -> Conditions:
    return Conditions(p.flight_category, p.wind_speed_kt, p.wind_gust_kt,
                      p.visibility_m, p.ceiling_ft, p.weather)


def _overlay(base: Conditions, p: TafPeriod) -> Conditions:
    """A change group only states what changes: the rest stays as in the base."""
    pick = lambda new, old: new if new is not None else old  # noqa: E731
    visibility = pick(p.visibility_m, base.visibility_m)
    ceiling = pick(p.ceiling_ft, base.ceiling_ft)
    return Conditions(
        flight_category=flight_category(visibility, ceiling) or base.flight_category,
        wind_speed_kt=pick(p.wind_speed_kt, base.wind_speed_kt),
        wind_gust_kt=pick(p.wind_gust_kt, base.wind_gust_kt),
        visibility_m=visibility,
        ceiling_ft=ceiling,
        weather=pick(p.weather, base.weather),
    )


def taf_base_at(taf: TafForecast, at: datetime) -> Conditions | None:
    """The prevailing forecast at `at`: BASE and FM replace it, BECMG changes it."""
    base: Conditions | None = None
    for p in sorted(taf.periods, key=lambda p: p.time_from):
        if p.time_from > at:
            break
        if p.change in ("BASE", "FM") and at < p.time_to:
            base = _period_conditions(p)
        elif p.change == "BECMG":
            base = _overlay(base, p) if base else _period_conditions(p)
    return base


def rate_taf_at(taf: TafForecast | None, at: datetime) -> RiskResult:
    if taf is None:
        return RiskResult("unknown", ["no TAF stored for this airport"])
    basis = f"TAF {taf.icao} issued {taf.issue_time.isoformat()} for {at.isoformat()}"
    if at >= taf.valid_to:
        return RiskResult("unknown", [f"no forecast that far ahead: the TAF ends at {taf.valid_to:%d %b %H:%M} UTC"],
                          basis=basis)
    if at < taf.valid_from:
        return RiskResult("unknown", [f"the TAF only starts at {taf.valid_from:%d %b %H:%M} UTC"], basis=basis)
    base = taf_base_at(taf, at)
    if base is None:
        return RiskResult("unknown", ["no base forecast at this time"], basis=basis)

    result = rate_conditions(base)
    level, reasons = result.level, list(result.reasons)
    for p in taf.periods:
        if p.change not in ("TEMPO", "PROB") or not p.time_from <= at < p.time_to:
            continue
        overlay = rate_conditions(_overlay(base, p))
        label = f"{p.change} {p.probability}%" if p.probability else p.change
        overlay_level = overlay.level
        if overlay_level == "severe" and p.probability and p.probability < LIKELY_PROBABILITY:
            overlay_level = "caution"
            label += " (unlikely, counted as caution)"
        if RANK[overlay_level] > RANK["ok"]:
            reasons += [f"{label}: {r}" for r in overlay.reasons]
        level = worst(level, overlay_level)
    return RiskResult(level, reasons, base, basis)


# --- en route ---------------------------------------------------------------------

def rate_sigmets(crossing: list[Sigmet]) -> RiskResult:
    if not crossing:
        return RiskResult("ok", [], basis="active SIGMETs checked along the route")
    level = "caution"
    reasons = []
    for s in crossing:
        if s.hazard in ("VA", "TC"):
            level = "severe"
        altitude = ""
        if s.base_ft is not None or s.top_ft is not None:
            altitude = f" from {s.base_ft or 0} to {s.top_ft or '?'} ft"
        reasons.append(f"SIGMET {s.fir_id} {s.series_id}: {s.qualifier or ''} {s.hazard}{altitude}".replace("  ", " "))
    return RiskResult(level, reasons, basis="active SIGMETs checked along the route")


DECISIONS = {
    "propose_alternatives": "The destination is forecast severe at arrival: consider an alternative airport.",
    "expect_departure_delay": "The origin is severe at departure time: expect a delay before departure.",
    "proceed_with_caution": "Conditions call for caution somewhere on the route.",
    "proceed": "No significant weather found.",
    "insufficient_data": "There is not enough weather data to rate this route.",
    "beyond_forecast": "No forecast covers this time yet: TAFs reach about 24 to 30 hours ahead.",
}


def route_decision(origin: RiskResult, destination: RiskResult, enroute: RiskResult,
                   beyond_forecast: bool = False) -> str:
    """beyond_forecast: the departure or the arrival is later than the forecasts reach."""
    if destination.level == "severe":
        return "propose_alternatives"
    if origin.level == "severe":
        return "expect_departure_delay"
    if beyond_forecast:
        return "beyond_forecast"
    overall = worst(origin.level, destination.level, enroute.level)
    if overall == "unknown" or "unknown" in (origin.level, destination.level):
        return "insufficient_data" if overall in ("unknown", "ok") else "proceed_with_caution"
    return "proceed_with_caution" if overall in ("caution", "severe") else "proceed"
