"""Analytics endpoints over a seeded in-memory store, with a fixed clock."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.auth.store import MemoryUserStore
from app.core.config import Settings
from app.data.models import (
    Airport, Coordinate, MetarObservation, Route, Sigmet, TafForecast, TafPeriod,
)
from app.data.store import MemoryStore
from app.etl.config import EtlSettings
from app.main import create_app

NOW = datetime(2026, 12, 14, 2, 0, tzinfo=timezone.utc)
ADMIN = {"email": "admin@test.dev", "password": "admin-password-123"}


def ago(minutes):
    return NOW - timedelta(minutes=minutes)


def airport(iata, icao, lat, lon, size, passengers):
    return Airport(iata=iata, icao=icao, name=iata, country_code="ES", latitude=lat, longitude=lon,
                   size=size, passengers=passengers, fetched_at=ago(60))


def metar(icao, minutes_ago, category="VFR", wind=8, gust=None):
    return MetarObservation(icao=icao, obs_time=ago(minutes_ago), flight_category=category,
                            wind_speed_kt=wind, wind_gust_kt=gust, visibility_m=10_000,
                            temp_c=6, raw=f"METAR {icao}", fetched_at=ago(minutes_ago))


def taf(icao, tempo=None):
    base = TafPeriod(time_from=ago(60), time_to=NOW + timedelta(hours=16), change="BASE",
                     wind_speed_kt=3, visibility_m=10_000, flight_category="VFR")
    periods = [base] + ([tempo] if tempo else [])
    return TafForecast(icao=icao, issue_time=ago(120), valid_from=ago(60),
                       valid_to=NOW + timedelta(hours=16), raw=f"TAF {icao}", periods=periods,
                       fetched_at=ago(60))


FOG_AT_MADRID = TafPeriod(time_from=NOW, time_to=NOW + timedelta(hours=8), change="TEMPO",
                          probability=40, visibility_m=4000, ceiling_ft=400, weather="BR")
STORM_OVER_ARAGON = Sigmet(
    fir_id="LECB", series_id="3", hazard="TS", qualifier="EMBD", valid_from=ago(30),
    valid_to=NOW + timedelta(hours=3), base_ft=0, top_ft=36000, raw="LECB SIGMET 3 ...",
    polygons=[[Coordinate(lat=a, lon=b) for a, b in ((40.8, -1.5), (40.8, 1.0), (41.9, 1.0), (41.9, -1.5))]],
    fetched_at=ago(30),
)


async def seed(store: MemoryStore):
    await store.upsert([
        airport("BCN", "LEBL", 41.297, 2.078, "large", 57_000_000),
        airport("MAD", "LEMD", 40.472, -3.561, "large", 66_000_000),
        airport("VLC", "LEVC", 39.489, -0.482, "large", 10_000_000),
        airport("ZAZ", "LEZG", 41.666, -1.042, "medium", 500_000),
        airport("GRO", "LEGE", 41.901, 2.760, "small", 2_000_000),
        Route(origin="BCN", dest="MAD", distance_km=484, flight_time_min=80,
              co2_kg_per_passenger=111, fetched_at=ago(60)),
        taf("LEMD", FOG_AT_MADRID), taf("LEVC"),
        STORM_OVER_ARAGON,
    ])
    # Eight half-hourly METARs each; Zaragoza foggy half the time, BCN windy.
    for i in range(8):
        await store.upsert([
            metar("LEBL", 30 * i, wind=20, gust=30 if i == 0 else None),
            metar("LEZG", 30 * i, category="IFR" if i % 2 else "VFR"),
            metar("LEMD", 30 * i, category="MVFR"),
        ])
    # Valencia: old data with a gap, so it is stale and has missing periods.
    await store.upsert([metar("LEVC", 600 + 30 * i) for i in range(6)])


@pytest.fixture
def client():
    store = MemoryStore()
    settings = Settings(_env_file=None, app_env="test", jwt_secret="t" * 40,
                        admin_email=ADMIN["email"], admin_password=ADMIN["password"])
    etl = EtlSettings(_env_file=None, etl_enabled=False, etl_airports="BCN,MAD,VLC,ZAZ")
    app = create_app(settings, etl, store=store, user_store=MemoryUserStore())
    app.state.analytics.clock = lambda: NOW
    with TestClient(app) as test_client:
        test_client.portal.call(seed, store)
        token = test_client.post("/auth/login", json=ADMIN).json()["access_token"]
        test_client.headers["Authorization"] = f"Bearer {token}"
        yield test_client


# --- briefing ----------------------------------------------------------------------

def test_briefing_combines_both_sources(client):
    body = client.get("/analytics/routes/BCN/MAD/briefing").json()
    assert body["route"] == {"distance_km": 484, "flight_time_min": 80,
                             "co2_kg_per_passenger": 111, "source": "airportmiles"}
    assert body["arrival_at"].startswith("2026-12-14T03:20")
    assert body["origin_at_departure"]["source"] == "observation"  # leaving now: the METAR
    assert body["origin_at_departure"]["risk"]["level"] == "caution"  # gust 30 kt
    assert body["destination_at_arrival"]["risk"]["level"] == "severe"  # TEMPO LIFR
    assert body["en_route"]["sigmets"] == 1
    assert body["decision"] == "propose_alternatives"
    assert body["data_quality"]["complete"] and not body["data_quality"]["stale"]


def test_briefing_after_the_fog_and_without_stored_route(client):
    later = client.get("/analytics/routes/BCN/MAD/briefing?departure_at=2026-12-14T09:00:00Z").json()
    assert later["destination_at_arrival"]["risk"]["level"] == "ok"
    estimated = client.get("/analytics/routes/MAD/VLC/briefing").json()
    assert estimated["route"]["source"] == "estimated"
    assert estimated["origin_at_departure"]["risk"]["level"] == "ok"


def test_briefing_does_not_rate_an_old_observation(client):
    body = client.get("/analytics/routes/VLC/ZAZ/briefing").json()
    # Valencia's latest METAR is 10 h old: its TAF is used instead.
    assert body["origin_at_departure"]["source"] == "forecast"
    assert body["origin_at_departure"]["raw_taf"] == "TAF LEVC"
    assert any("TAF LEZG" in m for m in body["data_quality"]["missing"])
    assert body["destination_at_arrival"]["risk"]["level"] == "unknown"


def test_briefing_errors(client):
    assert client.get("/analytics/routes/BCN/XXX/briefing").json()["error"]["code"] == "airport_not_found"
    assert client.get("/analytics/routes/BCN/BCN/briefing").status_code == 400
    assert client.get("/analytics/routes/BARCELONA/MAD/briefing").status_code == 400
    assert client.get("/analytics/routes/BCN/MAD/briefing", headers={"Authorization": ""}).status_code == 401


# --- alternatives, overview ------------------------------------------------------------

def test_alternatives_rank_usable_airports_near_destination(client):
    body = client.get("/analytics/routes/BCN/MAD/alternatives?max_distance_km=500").json()
    iatas = [a["airport"]["iata"] for a in body["alternatives"]]
    assert set(iatas) == {"VLC", "ZAZ"}  # GRO is small, BCN and MAD are the route itself
    assert all(a["risk"]["level"] in ("ok", "caution") for a in body["alternatives"])
    nearby_only = client.get("/analytics/routes/BCN/MAD/alternatives?max_distance_km=270").json()
    assert [a["airport"]["iata"] for a in nearby_only["alternatives"]] == ["ZAZ"]  # Valencia is ~280 km away


def test_country_overview_by_size(client):
    body = client.get("/analytics/countries/es/overview").json()
    assert body["airports_stored"] == 5
    assert body["airports_with_fresh_weather"] == 3  # Valencia is too old to count
    assert body["by_size"]["large"]["MVFR"] == 1 and body["by_size"]["medium"]["VFR"] == 1
    assert client.get("/analytics/countries/fr/overview").status_code == 404


# --- trend, ranking, sigmets -------------------------------------------------------------

def test_weather_trend_summary_and_gaps(client):
    body = client.get("/analytics/airports/VLC/weather?from=2026-12-13T11:00:00Z&to=2026-12-14T02:00:00Z").json()
    assert body["observations"] == 6
    assert body["summary"]["wind_speed_kt"]["avg"] == 8
    assert [g["to"][:16] for g in body["gaps"]] == ["2026-12-13T13:30", "2026-12-14T02:00"]
    assert not body["data_quality"]["complete"]


def test_weather_trend_range_validation(client):
    reversed_range = client.get("/analytics/airports/BCN/weather?from=2026-12-14T00:00:00Z&to=2026-12-13T00:00:00Z")
    assert reversed_range.json()["error"]["code"] == "invalid_range"
    too_long = client.get("/analytics/airports/BCN/weather?from=2026-10-01T00:00:00Z&to=2026-12-14T00:00:00Z")
    assert too_long.json()["error"]["code"] == "range_too_long"


def test_ranking_and_correlation(client):
    body = client.get("/analytics/airports/ranking?from=2026-12-13T20:00:00Z&to=2026-12-14T02:00:00Z").json()
    assert [r["iata"] for r in body["items"]] == ["ZAZ", "BCN", "MAD"]
    assert body["items"][0]["bad_weather_share"] == 0.5
    assert -1 <= body["correlation_passengers_bad_weather"] <= 0  # small airport, more fog here
    by_gust = client.get("/analytics/airports/ranking?sort=max_gust_kt&limit=1&from=2026-12-13T20:00:00Z").json()
    assert by_gust["items"][0]["iata"] == "BCN" and by_gust["total"] == 3


def test_sigmets_with_airports_under_them(client):
    body = client.get("/analytics/sigmets").json()
    assert body["total"] == 1
    assert body["items"][0]["airports_under"] == ["ZAZ"]
    assert client.get("/analytics/sigmets?at=2026-12-15T00:00:00Z").json()["total"] == 0


# --- departures later than now ---------------------------------------------------------

def test_later_departure_rates_the_origin_with_its_forecast(client):
    body = client.get("/analytics/routes/MAD/BCN/briefing?departure_at=2026-12-14T05:00:00Z").json()
    origin = body["origin_at_departure"]
    assert origin["source"] == "forecast" and origin["raw_taf"] == "TAF LEMD"
    assert origin["risk"]["level"] == "severe"  # the fog TEMPO at 05:00, not the METAR of 02:00
    assert body["decision"] == "expect_departure_delay"


def test_departure_beyond_the_forecasts(client):
    body = client.get("/analytics/routes/BCN/MAD/briefing?departure_at=2026-12-14T20:00:00Z").json()
    assert body["decision"] == "beyond_forecast"
    assert body["forecast_until"].startswith("2026-12-14T18:00")
    assert "no forecast that far ahead" in body["destination_at_arrival"]["risk"]["reasons"][0]


def test_departure_in_the_past_is_rejected(client):
    response = client.get("/analytics/routes/BCN/MAD/briefing?departure_at=2026-12-13T20:00:00Z")
    assert response.status_code == 400 and response.json()["error"]["code"] == "departure_in_past"


def test_alternatives_for_a_later_arrival_need_a_forecast(client):
    body = client.get("/analytics/routes/BCN/MAD/alternatives?max_distance_km=500"
                      "&departure_at=2026-12-14T07:00:00Z").json()
    # Zaragoza has no TAF: its METAR says nothing about an arrival five hours from now.
    assert [a["airport"]["iata"] for a in body["alternatives"]] == ["VLC"]


# --- airport list ------------------------------------------------------------------------

def test_airport_list_puts_followed_airports_first(client):
    body = client.get("/analytics/airports?country=es").json()
    assert body["total"] == 5 and body["with_weather"] == 4  # GRO is stored but not followed
    assert [a["iata"] for a in body["items"]][-1] == "GRO"
    assert body["items"][0]["size"] == "large" and body["items"][0]["weather"]
    only = client.get("/analytics/airports?weather_only=true").json()
    assert "GRO" not in [a["iata"] for a in only["items"]]


def test_a_taf_counts_as_stale_only_when_a_newer_one_must_exist():
    """TAFs are issued every 6 hours and fetched every hour: a 7-hour-old TAF can
    still be the latest one, a 9-hour-old one cannot."""
    from app.analytics.service import AnalyticsService

    service = AnalyticsService(MemoryStore(), EtlSettings(_env_file=None))
    assert timedelta(hours=7) < service.taf_max_age < timedelta(hours=9)
