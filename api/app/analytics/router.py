"""/analytics: cross-source analysis of the stored data (B2).

Every endpoint needs a logged-in user (any role). Four of the six combine
both sources: briefing, alternatives, country overview and ranking.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends, Path, Query, Request

from app.analytics.schemas import (
    AirportList,
    AlternativesOut,
    BriefingOut,
    OverviewOut,
    RankingOut,
    SigmetsOut,
    TrendOut,
)
from app.analytics.service import AnalyticsService
from app.core.deps import get_current_user

router = APIRouter(prefix="/analytics", tags=["analytics"], dependencies=[Depends(get_current_user)])



# A FastAPI parameter object must not be shared between parameters, so
# each one gets a fresh Path().
def iata_path():
    return Path(pattern=r"^[A-Za-z]{3}$", description="IATA code, for example BCN")


def country_path():
    return Path(pattern=r"^[A-Za-z]{2}$", description="ISO country code, for example ES")
ERRORS = {
    400: {"description": "Invalid parameters"},
    401: {"description": "Not logged in"},
    404: {"description": "Airport or country not in the database"},
}


def service(request: Request) -> AnalyticsService:
    return request.app.state.analytics


def utc(value: datetime | None) -> datetime | None:
    """A time without a zone is taken as UTC."""
    if value is None:
        return None
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


@router.get("/airports", response_model=AirportList, responses=ERRORS)
async def airport_list(
    country: str = Query("ES", pattern=r"^[A-Za-z]{2}$"),
    weather_only: bool = Query(False, description="Only airports followed by the weather ETLs"),
    analytics: AnalyticsService = Depends(service),
):
    """**AirportMiles.** Stored airports of a country with name and city, to choose a
    route from. Airports followed by the weather ETLs come first.

    Example: `GET /analytics/airports?country=ES&weather_only=true`"""
    return await analytics.airport_list(country, weather_only)


@router.get("/routes/{origin}/{dest}/briefing", response_model=BriefingOut, responses=ERRORS)
async def route_briefing(
    origin: str = iata_path(),
    dest: str = iata_path(),
    departure_at: datetime | None = Query(None, description="Planned departure (UTC). Default: now"),
    analytics: AnalyticsService = Depends(service),
):
    """**Both sources.** Route data (airportmiles) plus the weather at three places:

    - **Origin at departure:** the latest METAR when leaving within the next hour
      (unless it is older than the freshness limit), otherwise the origin's TAF at
      `departure_at`.
    - **Destination at arrival:** its TAF at `arrival_at` = `departure_at` + flight time.
    - **En route:** active SIGMETs whose area the straight route crosses (25 points).

    Each part gets a risk level with its reasons; `decision` combines them:
    destination severe → `propose_alternatives`; origin severe →
    `expect_departure_delay`; later than the TAFs reach (`forecast_until`) →
    `beyond_forecast`; any caution → `proceed_with_caution`; no data →
    `insufficient_data`; else `proceed`. Departures more than an hour in the past
    return 400.

    Example: `GET /analytics/routes/BCN/MAD/briefing?departure_at=2026-12-21T09:00:00Z`"""
    return await analytics.route_briefing(origin, dest, utc(departure_at))


@router.get("/routes/{origin}/{dest}/alternatives", response_model=AlternativesOut, responses=ERRORS)
async def route_alternatives(
    origin: str = iata_path(),
    dest: str = iata_path(),
    departure_at: datetime | None = Query(None, description="Planned departure (UTC). Default: now"),
    limit: int = Query(5, ge=1, le=20),
    max_distance_km: float = Query(400, gt=0, le=1500, description="Search radius around the destination"),
    analytics: AnalyticsService = Depends(service),
):
    """**Both sources.** Large and medium airports within `max_distance_km` of the
    destination (airportmiles), each rated with its TAF at its own arrival time; the
    latest METAR stands in only for arrivals within the next hour. Sorted by risk,
    then by distance to the planned destination; severe and unrated airports are
    listed in `rejected`.

    Example: `GET /analytics/routes/BCN/MAD/alternatives?max_distance_km=400&limit=5`"""
    return await analytics.route_alternatives(origin, dest, utc(departure_at), limit, max_distance_km)


@router.get("/countries/{country_code}/overview", response_model=OverviewOut, responses=ERRORS)
async def country_overview(country_code: str = country_path(), analytics: AnalyticsService = Depends(service)):
    """**Both sources.** Current flight category of every airport with a fresh METAR,
    grouped by airport size (from airportmiles). `ifr_or_worse_share` is the share
    of those airports in IFR or LIFR right now: 0.1 means one airport in ten.

    Example: `GET /analytics/countries/ES/overview`"""
    return await analytics.country_overview(country_code)


@router.get("/airports/ranking", response_model=RankingOut, responses=ERRORS)
async def airport_ranking(
    country: str = Query("ES", pattern=r"^[A-Za-z]{2}$"),
    start: datetime | None = Query(None, alias="from", description="Default: 7 days before 'to'"),
    end: datetime | None = Query(None, alias="to", description="Default: now"),
    sort: Literal["passengers", "bad_weather_share", "max_gust_kt", "avg_wind_kt"] = "bad_weather_share",
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    analytics: AnalyticsService = Depends(service),
):
    """**Both sources.** Passenger traffic (airportmiles) against how often each
    airport had bad weather (METAR) in the period, with their correlation.
    Airports with fewer than 6 METARs in the period are left out and named in
    `data_quality.missing`.

    Example: `GET /analytics/airports/ranking?from=2026-12-13T00:00:00Z&sort=passengers&limit=10`"""
    return await analytics.airport_ranking(country, utc(start), utc(end), sort, page, limit)


@router.get("/airports/{iata}/weather", response_model=TrendOut, responses=ERRORS)
async def weather_trend(
    iata: str = iata_path(),
    start: datetime | None = Query(None, alias="from", description="Default: 24 h before 'to'"),
    end: datetime | None = Query(None, alias="to", description="Default: now"),
    analytics: AnalyticsService = Depends(service),
):
    """Weather time series of one airport (at most 31 days): every METAR, the
    minimum, mean and maximum of wind, gusts, temperature and visibility, the
    count per flight category, and `gaps`, the periods longer than 90 minutes
    without a METAR (also listed in `data_quality.missing`).

    Example: `GET /analytics/airports/BCN/weather?from=2026-12-19T00:00:00Z&to=2026-12-20T00:00:00Z`"""
    return await analytics.weather_trend(iata, utc(start), utc(end))


@router.get("/sigmets", response_model=SigmetsOut, responses=ERRORS)
async def active_sigmets(
    at: datetime | None = Query(None, description="Default: now"),
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    analytics: AnalyticsService = Depends(service),
):
    """SIGMETs active at `at` in the configured flight information regions
    (ETL_FIRS), with the followed airports inside each area.

    Example: `GET /analytics/sigmets?at=2026-12-20T12:00:00Z`"""
    return await analytics.active_sigmets(utc(at), page, limit)
