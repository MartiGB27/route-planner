"""Domain records stored by the ETL and read by the analytics.

These models do not depend on the database: the repositories translate
them to and from whatever the chosen database stores.
The comment on each class names its natural key, which the ETL uses to
upsert (and so stay idempotent).
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict


class Record(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Runway(Record):
    ids: str
    length_m: int | None = None
    width_m: int | None = None
    surface: str | None = None
    lighted: bool | None = None


class Airport(Record):
    """Key: iata."""

    iata: str
    icao: str | None
    name: str
    city: str | None = None
    country_code: str
    latitude: float
    longitude: float
    elevation_m: int | None = None
    size: str | None = None  # large, medium, small
    passengers: int | None = None
    passengers_period: str | None = None
    runways: list[Runway] = []
    fetched_at: datetime


class Route(Record):
    """Key: (origin, dest)."""

    origin: str
    dest: str
    distance_km: float
    distance_nm: float | None = None
    great_circle_km: float | None = None
    flight_time_min: int | None = None
    co2_kg_per_passenger: float | None = None
    fetched_at: datetime


class MetarObservation(Record):
    """Key: (icao, obs_time)."""

    icao: str
    obs_time: datetime
    temp_c: float | None = None
    dewpoint_c: float | None = None
    wind_dir_deg: int | None = None  # None when variable or calm
    wind_variable: bool = False
    wind_speed_kt: int | None = None
    wind_gust_kt: int | None = None
    visibility_m: int | None = None
    ceiling_ft: int | None = None  # lowest BKN/OVC/VV layer, None if none
    altimeter_hpa: float | None = None
    weather: str | None = None  # present weather, for example "TSRA"
    flight_category: str | None = None  # VFR, MVFR, IFR, LIFR
    raw: str
    fetched_at: datetime


class TafPeriod(Record):
    """One line of a TAF. TEMPO, PROB and BECMG periods only carry what changes:
    a None field means 'as in the base forecast'."""

    time_from: datetime
    time_to: datetime
    change: str  # BASE, FM, BECMG, TEMPO, PROB
    probability: int | None = None
    wind_dir_deg: int | None = None
    wind_variable: bool = False
    wind_speed_kt: int | None = None
    wind_gust_kt: int | None = None
    visibility_m: int | None = None
    ceiling_ft: int | None = None  # lowest BKN/OVC layer or vertical visibility
    weather: str | None = None
    flight_category: str | None = None  # from this period's own fields


class TafForecast(Record):
    """Key: (icao, issue_time)."""

    icao: str
    issue_time: datetime
    valid_from: datetime
    valid_to: datetime
    raw: str
    periods: list[TafPeriod]
    fetched_at: datetime


class Coordinate(Record):
    lat: float
    lon: float


class Sigmet(Record):
    """Key: (fir_id, series_id, valid_from)."""

    fir_id: str
    fir_name: str | None = None
    issuer_icao: str | None = None
    series_id: str
    sigmet_type: str | None = None  # OBS or FCST
    hazard: str  # TS, TURB, ICE, MTW, VA, TC...
    qualifier: str | None = None
    issue_time: datetime | None = None
    valid_from: datetime
    valid_to: datetime
    base_ft: int | None = None
    top_ft: int | None = None
    geometry: str | None = None
    polygons: list[list[Coordinate]] = []  # usually one; several when crossing 180°
    movement_dir: str | None = None
    movement_speed_kt: int | None = None
    change: str | None = None  # NC, WKN, INTSF
    raw: str
    fetched_at: datetime


# --- ETL bookkeeping ----------------------------------------------------------

RUN_STATUSES = ("queued", "running", "success", "partial", "failed")


class EtlRun(Record):
    """Key: run_id. One execution of one ETL source."""

    run_id: str
    source: str
    status: str  # queued, running, success, partial, failed
    triggered_by: str  # "scheduler" or the admin's user id
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    fetched: int = 0  # raw records received from the source
    stored: int = 0  # records inserted or changed
    errors: list[str] = []

    @property
    def active(self) -> bool:
        return self.status in ("queued", "running")


class SourceStatus(Record):
    """Key: source. What /health reports for each ETL source."""

    source: str
    last_success_at: datetime | None = None
    last_error_at: datetime | None = None
    last_error: str | None = None
    last_run_id: str | None = None
