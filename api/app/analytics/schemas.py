"""Response models of /analytics, with the meaning of every metric.

The descriptions appear in the OpenAPI documentation at /docs.
"""

from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field

Level = Literal["unknown", "ok", "caution", "severe"]


class Risk(BaseModel):
    level: Level = Field(description="ok, caution or severe; unknown without data. "
                                     "Thresholds are listed in the API description.")
    reasons: list[str] = Field(description="What raised the level, in plain words")
    basis: str | None = Field(None, description="The observation or forecast the rating used")


class QualityItem(BaseModel):
    source: str = Field(description="airportmiles or aviationweather")
    about: str = Field(description="Which record, for example 'METAR LEBL' or 'TAF LEMD'")
    time: datetime = Field(description="Observation, issue or fetch time of that data")
    age_minutes: int = Field(description="Minutes between that time and the answer")
    stale: bool = Field(description="True when older than the source's freshness limit")


class DataQuality(BaseModel):
    """Present in every analytics response: how fresh and complete the answer is."""

    complete: bool = Field(description="False when some data the answer needs is missing")
    stale: bool = Field(description="True when any data used is older than its limit")
    items: list[QualityItem] = Field(description="Every stored record the answer used")
    missing: list[str] = Field(description="Data the answer needed and did not find, in plain words")


class AirportBrief(BaseModel):
    iata: str
    icao: str | None
    name: str
    city: str | None
    latitude: float
    longitude: float
    size: str | None = Field(description="large, medium or small, from airportmiles (by yearly passengers)")


class AirportListItem(AirportBrief):
    country_code: str
    passengers: int | None = Field(description="Yearly passengers reported by airportmiles (Eurostat)")
    weather: bool = Field(description="True if the weather ETLs follow this airport (ETL_AIRPORTS), "
                                      "so routes from or to it can be rated")


class AirportList(BaseModel):
    country_code: str
    total: int = Field(description="Airports listed")
    with_weather: int = Field(description="How many of them the weather ETLs follow")
    items: list[AirportListItem] = Field(description="Airports with weather first, then by size and city")

    model_config = {"json_schema_extra": {"examples": [{
        "country_code": "ES", "total": 2, "with_weather": 2,
        "items": [
            {"iata": "MAD", "icao": "LEMD", "name": "Madrid-Barajas", "city": "Madrid", "latitude": 40.472,
             "longitude": -3.561, "size": "large", "country_code": "ES", "passengers": 66000000, "weather": True},
            {"iata": "BCN", "icao": "LEBL", "name": "Barcelona", "city": "Barcelona", "latitude": 41.297,
             "longitude": 2.078, "size": "large", "country_code": "ES", "passengers": 57000000, "weather": True},
        ],
    }]}}


class RouteInfo(BaseModel):
    distance_km: float = Field(description="Great-circle distance between the airports")
    flight_time_min: int = Field(description="Flight time in minutes, gate to gate")
    co2_kg_per_passenger: float | None = Field(description="From airportmiles; null when estimated")
    source: Literal["airportmiles", "estimated"] = Field(
        description="'estimated' when the route is not stored: great-circle distance "
                    "at ~780 km/h plus 25 minutes")


class OriginAtDeparture(BaseModel):
    risk: Risk
    source: Literal["observation", "forecast"] = Field(
        description="observation: the latest METAR (departure within the next hour); "
                    "forecast: the TAF at the departure time")
    raw_metar: str | None = Field(description="The METAR used, as published")
    raw_taf: str | None = Field(description="The TAF used, as published")
    flight_category: str | None = Field(description="VFR, MVFR, IFR or LIFR of the METAR used "
                                                    "(null when rated from the forecast)")


class DestinationAtArrival(BaseModel):
    risk: Risk
    raw_taf: str | None = Field(description="The TAF used, as published")


class EnRoute(BaseModel):
    risk: Risk
    sigmets: int = Field(description="Active SIGMETs whose area the straight route crosses")


class BriefingOut(BaseModel):
    origin: AirportBrief
    destination: AirportBrief
    route: RouteInfo
    departure_at: datetime
    arrival_at: datetime = Field(description="departure_at + flight_time_min")
    forecast_until: datetime | None = Field(
        None, description="End of the shorter of the two TAFs: later departures cannot be rated")
    origin_at_departure: OriginAtDeparture = Field(
        description="Weather at the origin at departure: METAR if leaving within the hour, else TAF")
    destination_at_arrival: DestinationAtArrival = Field(description="TAF of the destination at arrival_at")
    en_route: EnRoute
    overall_level: Level = Field(description="The worst of the three ratings")
    decision: Literal["propose_alternatives", "expect_departure_delay",
                      "proceed_with_caution", "proceed", "insufficient_data", "beyond_forecast"]
    decision_text: str = Field(description="The decision in one sentence, for the interface")
    data_quality: DataQuality

    model_config = {"json_schema_extra": {"examples": [{
        "origin": {"iata": "BCN", "icao": "LEBL", "name": "Barcelona", "city": "Barcelona",
                   "latitude": 41.3, "longitude": 2.08, "size": "large"},
        "destination": {"iata": "MAD", "icao": "LEMD", "name": "Madrid", "city": "Madrid",
                        "latitude": 40.47, "longitude": -3.56, "size": "large"},
        "route": {"distance_km": 484, "flight_time_min": 80, "co2_kg_per_passenger": 111, "source": "airportmiles"},
        "departure_at": "2026-12-14T02:00:00Z", "arrival_at": "2026-12-14T03:20:00Z",
        "forecast_until": "2026-12-15T06:00:00Z",
        "origin_at_departure": {"risk": {"level": "ok", "reasons": [], "basis": "METAR LEBL ..."},
                                "source": "observation", "raw_metar": "METAR LEBL 140130Z 32010KT CAVOK 08/03 Q1026",
                                "raw_taf": None, "flight_category": "VFR"},
        "destination_at_arrival": {"risk": {"level": "severe", "reasons": [
            "TEMPO 40%: LIFR: ceiling under 500 ft or visibility under 1 statute mile"], "basis": "TAF LEMD ..."},
            "raw_taf": "TAF LEMD 131100Z ..."},
        "en_route": {"risk": {"level": "ok", "reasons": [], "basis": "active SIGMETs checked along the route"}, "sigmets": 0},
        "overall_level": "severe", "decision": "propose_alternatives",
        "decision_text": "The destination is forecast severe at arrival: consider an alternative airport.",
        "data_quality": {"complete": True, "stale": False, "items": [
            {"source": "aviationweather", "about": "TAF LEMD", "time": "2026-12-13T23:00:00Z",
             "age_minutes": 180, "stale": False}], "missing": []},
    }]}}


class Alternative(BaseModel):
    airport: AirportBrief
    distance_to_destination_km: float = Field(description="Great-circle distance to the planned destination")
    route_from_origin: RouteInfo = Field(description="Flight from the origin to this airport")
    arrival_at: datetime = Field(description="departure_at + flight time to this airport")
    risk: Risk = Field(description="The airport's TAF at arrival_at; the latest METAR only when "
                                   "arriving within the next hour and no TAF covers that time")


class Rejected(BaseModel):
    iata: str
    level: Level = Field(description="severe, or unknown when there is no usable weather")


class AlternativesOut(BaseModel):
    origin: str
    destination: str
    departure_at: datetime
    max_distance_km: float
    alternatives: list[Alternative] = Field(description="Usable airports (ok or caution), best first: "
                                                        "lowest risk, then closest to the destination")
    rejected: list[Rejected] = Field(description="Nearby airports left out for severe or unknown weather")
    data_quality: DataQuality

    model_config = {"json_schema_extra": {"examples": [{
        "origin": "BCN", "destination": "MAD", "departure_at": "2026-12-20T11:00:00Z", "max_distance_km": 400,
        "alternatives": [{
            "airport": {"iata": "VLC", "icao": "LEVC", "name": "Valencia", "city": "Valencia",
                        "latitude": 39.489, "longitude": -0.482, "size": "large"},
            "distance_to_destination_km": 284.2,
            "route_from_origin": {"distance_km": 295.6, "flight_time_min": 48,
                                  "co2_kg_per_passenger": None, "source": "estimated"},
            "arrival_at": "2026-12-20T11:48:00Z",
            "risk": {"level": "ok", "reasons": [], "basis": "TAF LEVC issued 2026-12-20T09:00:00+00:00 "
                                                             "for 2026-12-20T11:48:00+00:00"}}],
        "rejected": [{"iata": "ZAZ", "level": "severe"}],
        "data_quality": {"complete": True, "stale": False, "items": [
            {"source": "aviationweather", "about": "TAF LEVC", "time": "2026-12-20T09:00:00Z",
             "age_minutes": 120, "stale": False}], "missing": []},
    }]}}


class OverviewAirport(BaseModel):
    iata: str
    size: str | None = Field(description="large, medium or small, from airportmiles")
    flight_category: str | None = Field(description="VFR, MVFR, IFR or LIFR from the latest METAR")
    risk_level: Level = Field(description="Risk of the latest METAR")
    observed_at: datetime = Field(description="Time of the latest METAR")
    fresh: bool = Field(description="False when that METAR is older than the freshness limit "
                                    "(it is then left out of by_size and ifr_or_worse_share)")


class OverviewOut(BaseModel):
    country_code: str
    airports_stored: int = Field(description="Airports of the country stored from airportmiles")
    airports_with_fresh_weather: int = Field(description="How many of them have a recent METAR")
    ifr_or_worse_share: float | None = Field(description="Share of airports with fresh weather "
                                                         "that are IFR or LIFR now (0-1)")
    by_size: dict[str, dict[str, int]] = Field(description="Airports per size (from airportmiles) "
                                                           "and current flight category (from METAR)")
    airports: list[OverviewAirport]
    data_quality: DataQuality

    model_config = {"json_schema_extra": {"examples": [{
        "country_code": "ES", "airports_stored": 42, "airports_with_fresh_weather": 18,
        "ifr_or_worse_share": 0.111,
        "by_size": {"large": {"VFR": 8, "MVFR": 1, "IFR": 1, "LIFR": 0},
                    "medium": {"VFR": 6, "MVFR": 1, "IFR": 0, "LIFR": 1}},
        "airports": [{"iata": "BCN", "size": "large", "flight_category": "VFR", "risk_level": "ok",
                      "observed_at": "2026-12-20T11:00:00Z", "fresh": True}],
        "data_quality": {"complete": True, "stale": False, "items": [
            {"source": "aviationweather", "about": "METAR LEBL", "time": "2026-12-20T11:00:00Z",
             "age_minutes": 12, "stale": False}], "missing": []},
    }]}}


class Stats(BaseModel):
    """Minimum, maximum and mean over the METARs of the period that report the value."""

    min: float
    max: float
    avg: float


class TrendSummary(BaseModel):
    wind_speed_kt: Stats | None = Field(description="Mean wind in knots")
    wind_gust_kt: Stats | None = Field(description="Gusts in knots; null when none was reported")
    temperature_c: Stats | None = Field(description="Air temperature in degrees Celsius")
    visibility_m: Stats | None = Field(description="Visibility in metres (10000 means 10 km or more)")
    flight_categories: dict[str, int] = Field(description="Observations per flight category")


class TrendPoint(BaseModel):
    """One METAR. Values are null when the METAR does not report them."""

    time: datetime = Field(description="Observation time")
    wind_speed_kt: int | None
    wind_gust_kt: int | None
    temperature_c: float | None
    visibility_m: int | None
    ceiling_ft: int | None = Field(description="Lowest broken or overcast layer; null when there is none")
    flight_category: str | None


class Gap(BaseModel):
    from_: datetime = Field(alias="from")
    to: datetime

    model_config = {"populate_by_name": True}


class TrendOut(BaseModel):
    airport: AirportBrief
    from_: datetime = Field(alias="from")
    to: datetime
    observations: int = Field(description="METARs in the period")
    summary: TrendSummary
    points: list[TrendPoint] = Field(description="The METARs of the period, oldest first")
    gaps: list[Gap] = Field(description="Periods longer than 90 minutes without a METAR")
    data_quality: DataQuality

    model_config = {"populate_by_name": True, "json_schema_extra": {"examples": [{
        "airport": {"iata": "BCN", "icao": "LEBL", "name": "Barcelona", "city": "Barcelona",
                    "latitude": 41.297, "longitude": 2.078, "size": "large"},
        "from": "2026-12-19T11:00:00Z", "to": "2026-12-20T11:00:00Z", "observations": 47,
        "summary": {"wind_speed_kt": {"min": 2, "max": 16, "avg": 7.9}, "wind_gust_kt": None,
                    "temperature_c": {"min": 3.2, "max": 13.8, "avg": 8.5},
                    "visibility_m": {"min": 6000, "max": 10000, "avg": 9800},
                    "flight_categories": {"VFR": 44, "MVFR": 3}},
        "points": [{"time": "2026-12-19T11:30:00Z", "wind_speed_kt": 4, "wind_gust_kt": None,
                    "temperature_c": 11.3, "visibility_m": 10000, "ceiling_ft": None, "flight_category": "VFR"}],
        "gaps": [{"from": "2026-12-20T02:30:00Z", "to": "2026-12-20T04:30:00Z"}],
        "data_quality": {"complete": False, "stale": False, "items": [
            {"source": "aviationweather", "about": "METAR LEBL", "time": "2026-12-20T11:00:00Z",
             "age_minutes": 5, "stale": False}], "missing": ["aviationweather: no METAR from 2026-12-20T02:30:00+00:00 to 2026-12-20T04:30:00+00:00"]},
    }]}}


class RankingRow(BaseModel):
    iata: str
    name: str
    size: str | None
    passengers: int | None = Field(description="Yearly passengers reported by airportmiles (Eurostat)")
    passengers_period: str | None = Field(description="Year or month the passenger figure refers to")
    observations: int = Field(description="METARs in the period (airports with fewer than 6 are left out)")
    bad_weather_share: float = Field(description="Share of METARs that were IFR or LIFR (0-1): "
                                                 "0.2 means bad weather a fifth of the time")
    avg_wind_kt: float = Field(description="Mean wind of the period in knots")
    max_gust_kt: int = Field(description="Highest gust, or wind when no gust was reported")


class RankingOut(BaseModel):
    country_code: str
    from_: datetime = Field(alias="from")
    to: datetime
    sort: str = Field(description="Field the items are sorted by, highest first")
    correlation_passengers_bad_weather: float | None = Field(
        description="Pearson correlation between log10(passengers) and bad_weather_share "
                    "across airports (-1 to 1). Near 0: busy airports do not have more or less "
                    "bad weather; above 0.5 or below -0.5: a clear relation. Null with fewer than "
                    "3 airports or no variation.")
    items: list[RankingRow]
    page: int
    limit: int
    total: int = Field(description="Airports ranked, across all pages")
    data_quality: DataQuality

    model_config = {"populate_by_name": True, "json_schema_extra": {"examples": [{
        "country_code": "ES", "from": "2026-12-13T11:00:00Z", "to": "2026-12-20T11:00:00Z",
        "sort": "bad_weather_share", "correlation_passengers_bad_weather": -0.16,
        "items": [{"iata": "MAD", "name": "Madrid-Barajas", "size": "large", "passengers": 66000000,
                   "passengers_period": "2025", "observations": 336, "bad_weather_share": 0.236,
                   "avg_wind_kt": 8.4, "max_gust_kt": 30}],
        "page": 1, "limit": 20, "total": 18,
        "data_quality": {"complete": True, "stale": False, "items": [], "missing": []},
    }]}}


class SigmetRow(BaseModel):
    fir_id: str = Field(description="Flight information region: LECB Barcelona, LECM Madrid, GCCC Canarias")
    fir_name: str | None
    series_id: str = Field(description="SIGMET number within the region")
    hazard: str = Field(description="TS thunderstorm, TURB turbulence, ICE icing, MTW mountain wave, "
                                    "VA volcanic ash, TC tropical cyclone...")
    qualifier: str | None = Field(description="EMBD embedded, OBSC obscured, SEV severe, ...")
    valid_from: datetime
    valid_to: datetime
    base_ft: int | None = Field(description="Lowest altitude affected, in feet")
    top_ft: int | None = Field(description="Highest altitude affected, in feet")
    movement: str | None = Field(description="Direction and speed the area moves")
    airports_under: list[str] = Field(description="Configured airports inside the SIGMET area")
    raw: str


class SigmetsOut(BaseModel):
    at: datetime = Field(description="The time the SIGMETs are active at")
    firs: list[str] = Field(description="Flight information regions checked")
    items: list[SigmetRow]
    page: int
    limit: int
    total: int
    data_quality: DataQuality

    model_config = {"json_schema_extra": {"examples": [{
        "at": "2026-12-20T11:00:00Z", "firs": ["LECB", "LECM", "GCCC"],
        "items": [{"fir_id": "LECB", "fir_name": None, "series_id": "3", "hazard": "TS", "qualifier": "EMBD",
                   "valid_from": "2026-12-20T10:20:00Z", "valid_to": "2026-12-20T14:00:00Z",
                   "base_ft": 0, "top_ft": 36000, "movement": "NE 15 kt", "airports_under": ["ZAZ"],
                   "raw": "LECB SIGMET 3 VALID 201020/201400 LECM- LECB BARCELONA FIR EMBD TS OBS ... "
                          "TOP FL360 MOV NE 15KT NC="}],
        "page": 1, "limit": 20, "total": 1,
        "data_quality": {"complete": True, "stale": False, "items": [
            {"source": "aviationweather", "about": "SIGMET feed", "time": "2026-12-20T10:30:00Z",
             "age_minutes": 30, "stale": False}], "missing": []},
    }]}}
