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
    source: str
    about: str
    time: datetime = Field(description="Observation, issue or fetch time of that data")
    age_minutes: int
    stale: bool = Field(description="True when older than the source's freshness limit")


class DataQuality(BaseModel):
    """Present in every analytics response: how fresh and complete the answer is."""

    complete: bool = Field(description="False when some data the answer needs is missing")
    stale: bool = Field(description="True when any data used is older than its limit")
    items: list[QualityItem]
    missing: list[str]


class AirportBrief(BaseModel):
    iata: str
    icao: str | None
    name: str
    city: str | None
    latitude: float
    longitude: float
    size: str | None


class AirportListItem(AirportBrief):
    country_code: str
    passengers: int | None
    weather: bool = Field(description="True if the weather ETLs follow this airport (ETL_AIRPORTS), "
                                      "so routes from or to it can be rated")


class AirportList(BaseModel):
    country_code: str
    total: int
    with_weather: int
    items: list[AirportListItem] = Field(description="Airports with weather first, then by size and city")


class RouteInfo(BaseModel):
    distance_km: float
    flight_time_min: int = Field(description="Estimated block time")
    co2_kg_per_passenger: float | None
    source: Literal["airportmiles", "estimated"] = Field(
        description="'estimated' when the route is not stored: great-circle distance "
                    "at ~780 km/h plus 25 minutes")


class OriginAtDeparture(BaseModel):
    risk: Risk
    source: Literal["observation", "forecast"] = Field(
        description="observation: the latest METAR (departure within the next hour); "
                    "forecast: the TAF at the departure time")
    raw_metar: str | None
    raw_taf: str | None
    flight_category: str | None


class DestinationAtArrival(BaseModel):
    risk: Risk
    raw_taf: str | None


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
    decision_text: str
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
        "data_quality": {"complete": True, "stale": False, "items": [], "missing": []},
    }]}}


class Alternative(BaseModel):
    airport: AirportBrief
    distance_to_destination_km: float
    route_from_origin: RouteInfo
    arrival_at: datetime
    risk: Risk = Field(description="TAF at arrival, or the latest METAR when there is no TAF")


class Rejected(BaseModel):
    iata: str
    level: Level


class AlternativesOut(BaseModel):
    origin: str
    destination: str
    departure_at: datetime
    max_distance_km: float
    alternatives: list[Alternative] = Field(description="Usable airports (ok or caution), best first: "
                                                        "lowest risk, then closest to the destination")
    rejected: list[Rejected] = Field(description="Nearby airports left out for severe or unknown weather")
    data_quality: DataQuality


class OverviewAirport(BaseModel):
    iata: str
    size: str | None
    flight_category: str | None
    risk_level: Level
    observed_at: datetime
    fresh: bool


class OverviewOut(BaseModel):
    country_code: str
    airports_stored: int
    airports_with_fresh_weather: int
    ifr_or_worse_share: float | None = Field(description="Share of airports with fresh weather "
                                                         "that are IFR or LIFR now (0-1)")
    by_size: dict[str, dict[str, int]] = Field(description="Airports per size (from airportmiles) "
                                                           "and current flight category (from METAR)")
    airports: list[OverviewAirport]
    data_quality: DataQuality


class Stats(BaseModel):
    min: float
    max: float
    avg: float


class TrendSummary(BaseModel):
    wind_speed_kt: Stats | None
    wind_gust_kt: Stats | None
    temperature_c: Stats | None
    visibility_m: Stats | None
    flight_categories: dict[str, int] = Field(description="Observations per flight category")


class TrendPoint(BaseModel):
    time: datetime
    wind_speed_kt: int | None
    wind_gust_kt: int | None
    temperature_c: float | None
    visibility_m: int | None
    ceiling_ft: int | None
    flight_category: str | None


class Gap(BaseModel):
    from_: datetime = Field(alias="from")
    to: datetime

    model_config = {"populate_by_name": True}


class TrendOut(BaseModel):
    airport: AirportBrief
    from_: datetime = Field(alias="from")
    to: datetime
    observations: int
    summary: TrendSummary
    points: list[TrendPoint]
    gaps: list[Gap] = Field(description="Periods longer than 90 minutes without a METAR")
    data_quality: DataQuality

    model_config = {"populate_by_name": True}


class RankingRow(BaseModel):
    iata: str
    name: str
    size: str | None
    passengers: int | None = Field(description="Yearly passengers reported by airportmiles (Eurostat)")
    passengers_period: str | None
    observations: int = Field(description="METARs in the period")
    bad_weather_share: float = Field(description="Share of METARs that were IFR or LIFR (0-1)")
    avg_wind_kt: float
    max_gust_kt: int = Field(description="Highest gust, or wind when no gust was reported")


class RankingOut(BaseModel):
    country_code: str
    from_: datetime = Field(alias="from")
    to: datetime
    sort: str
    correlation_passengers_bad_weather: float | None = Field(
        description="Pearson correlation between log10(passengers) and bad_weather_share "
                    "across airports (-1 to 1). Null with fewer than 3 airports or no variation.")
    items: list[RankingRow]
    page: int
    limit: int
    total: int
    data_quality: DataQuality

    model_config = {"populate_by_name": True}


class SigmetRow(BaseModel):
    fir_id: str
    fir_name: str | None
    series_id: str
    hazard: str = Field(description="TS thunderstorm, TURB turbulence, ICE icing, MTW mountain wave, "
                                    "VA volcanic ash, TC tropical cyclone...")
    qualifier: str | None
    valid_from: datetime
    valid_to: datetime
    base_ft: int | None
    top_ft: int | None
    movement: str | None
    airports_under: list[str] = Field(description="Configured airports inside the SIGMET area")
    raw: str


class SigmetsOut(BaseModel):
    at: datetime
    firs: list[str]
    items: list[SigmetRow]
    page: int
    limit: int
    total: int
    data_quality: DataQuality
