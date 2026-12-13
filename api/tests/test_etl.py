"""ETL engine tests: the external APIs are mocked with respx, storage is in memory."""

from datetime import datetime, timezone

import httpx
import pytest
import respx

from app.data.models import Airport
from app.data.store import MemoryStore
from app.etl.config import EtlSettings
from app.etl.runner import UnknownSourceError, build_runner
from app.etl.scheduler import shutdown_scheduler, start_scheduler

AM = "https://am.test/api/v1"
AW = "https://aw.test/api/site"
NOW = datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc)

COUNTRY = {"airports": [
    {"iata": "BCN", "icao": "LEBL", "name": "Barcelona", "country": "ES",
     "latitude": 41.3, "longitude": 2.08, "size": "large"},
    {"iata": "MAD", "icao": "LEMD", "name": "Madrid", "country": "ES",
     "latitude": 40.49, "longitude": -3.57, "size": "large"},
]}


def airport_detail(iata, icao):
    return {"airport": {"iata": iata, "icao": icao, "name": iata, "country": {"code": "ES"},
                        "latitude": 40.0, "longitude": 0.0, "size": "large",
                        "runways": [{"ids": "06/24", "lengthM": 3000}]}}


ROUTE = {"key": "BCN-MAD", "from": {"iata": "BCN"}, "to": {"iata": "MAD"},
         "distance": {"km": 484}, "flightTime": {"estimateMin": 80}}


def metar(icao, obs_time=1796853600):
    return {"icaoId": icao, "obsTime": obs_time, "wdir": 320, "wspd": 10, "visib": "6+",
            "clouds": [], "fltCat": "VFR", "rawOb": f"METAR {icao} ..."}


SIGMET = {"firId": "LECB", "seriesId": "1", "hazard": "TS", "validTimeFrom": 1796850000,
          "validTimeTo": 1796860000, "rawSigmet": "LECB SIGMET 1 ..."}


@pytest.fixture
def settings():
    return EtlSettings(
        _env_file=None,
        airportmiles_base_url=AM,
        aviationweather_base_url=AW,
        http_max_attempts=2,
        http_backoff_base=0,
        http_request_delay_seconds=0,
        etl_airports="BCN,MAD",
        etl_routes="BCN-MAD",
        etl_firs="LECB",
    )


@pytest.fixture
def store():
    return MemoryStore()


@pytest.fixture
def runner(store, settings):
    return build_runner(store, settings)


def mock_airportmiles(mad_status=200):
    respx.get(f"{AM}/countries/spain.json").mock(return_value=httpx.Response(200, json=COUNTRY))
    respx.get(f"{AM}/airports/bcn.json").mock(
        return_value=httpx.Response(200, json=airport_detail("BCN", "LEBL")))
    respx.get(f"{AM}/airports/mad.json").mock(
        return_value=httpx.Response(mad_status, json=airport_detail("MAD", "LEMD")))
    respx.get(f"{AM}/routes/bcn-mad.json").mock(return_value=httpx.Response(200, json=ROUTE))


async def load_airports(store):
    for iata, icao in (("BCN", "LEBL"), ("MAD", "LEMD")):
        await store.upsert([Airport(iata=iata, icao=icao, name=iata, country_code="ES",
                                    latitude=40.0, longitude=0.0, fetched_at=NOW)])


# --- airports ---------------------------------------------------------------

@respx.mock
async def test_airports_etl_stores_details_and_routes(runner, store):
    mock_airportmiles()
    run = await runner.run_now("airports", "test")
    assert run.status == "success", run.errors
    assert (run.fetched, run.stored) == (4, 3)  # 4 responses; BCN, MAD and the route
    assert (await store.get_airport("BCN")).runways  # details replaced the light entry
    assert (await store.get_route("BCN", "MAD")).flight_time_min == 80


@respx.mock
async def test_airports_etl_is_idempotent(runner):
    mock_airportmiles()
    await runner.run_now("airports", "test")
    second = await runner.run_now("airports", "test")
    assert second.status == "success"
    assert second.stored == 0


@respx.mock
async def test_airports_etl_partial_when_one_call_fails(runner, store):
    mock_airportmiles(mad_status=404)
    run = await runner.run_now("airports", "test")
    assert run.status == "partial"
    assert any("MAD" in e for e in run.errors)
    assert await store.get_airport("MAD")  # still known from the country list


@respx.mock
async def test_source_down_fails_without_raising(runner, store):
    route = respx.get(url__startswith=AM).mock(side_effect=httpx.ConnectError("blocked"))
    run = await runner.run_now("airports", "test")
    assert run.status == "failed"
    assert route.call_count <= 3 * 2  # gave up after 3 transient failures in a row
    status = await store.get_status("airports")
    assert status.last_success_at is None and "connection error" in status.last_error


# --- weather ----------------------------------------------------------------

async def test_weather_etl_needs_airports_first(runner):
    run = await runner.run_now("metar", "test")
    assert run.status == "failed"
    assert "airports" in run.errors[-1]


@respx.mock
async def test_metar_etl_one_call_for_all_airports_and_idempotent(runner, store):
    await load_airports(store)
    call = respx.get(f"{AW}/metar").mock(
        return_value=httpx.Response(200, json=[metar("LEBL"), metar("LEMD")]))
    first = await runner.run_now("metar", "test")
    second = await runner.run_now("metar", "test")
    assert (first.status, first.stored) == ("success", 2)
    assert second.stored == 0
    assert call.calls.last.request.url.params["ids"] == "LEBL,LEMD"


@respx.mock
async def test_failed_run_keeps_stored_data(runner, store):
    await load_airports(store)
    respx.get(f"{AW}/metar").mock(side_effect=[
        httpx.Response(200, json=[metar("LEBL")]),
        httpx.Response(503), httpx.Response(503),
    ])
    ok = await runner.run_now("metar", "test")
    failed = await runner.run_now("metar", "test")
    assert (ok.status, failed.status) == ("success", "failed")
    assert await store.latest_metar("LEBL")  # old data still served
    status = await store.get_status("metar")
    assert status.last_success_at is not None and status.last_error_at is not None


@respx.mock
async def test_sigmet_etl_keeps_only_configured_firs(runner, store):
    respx.get(f"{AW}/sigmet").mock(return_value=httpx.Response(
        200, json=[SIGMET, SIGMET | {"firId": "WAAF"}]))
    run = await runner.run_now("sigmet", "test")
    assert (run.fetched, run.stored) == (2, 1)
    at = datetime(2026, 12, 9, 21, 0, tzinfo=timezone.utc)
    assert [s.fir_id for s in await store.active_sigmets(at)] == ["LECB"]


# --- runner and scheduler -----------------------------------------------------

@respx.mock
async def test_start_returns_queued_run_and_does_not_duplicate(runner, store):
    await load_airports(store)
    respx.get(f"{AW}/taf").mock(return_value=httpx.Response(204))
    first = await runner.start("taf", "admin-1")
    again = await runner.start("taf", "admin-2")
    assert first.status == "queued"
    assert again.run_id == first.run_id  # one active run per source
    await runner.wait_all()
    assert (await store.get_run(first.run_id)).status == "success"


async def test_unknown_source(runner):
    with pytest.raises(UnknownSourceError):
        await runner.start("weather", "test")


async def test_history_is_paginated_newest_first(runner, store):
    for _ in range(3):
        await runner.run_now("metar", "test")  # fails fast: no airports
    page, total = await store.list_runs("metar", page=1, limit=2)
    assert total == 3 and len(page) == 2
    assert page[0].created_at >= page[1].created_at


async def test_scheduler_has_one_job_per_source(runner, settings):
    scheduler = start_scheduler(runner, settings)
    try:
        assert {job.id for job in scheduler.get_jobs()} == {
            "etl-airports", "etl-metar", "etl-taf", "etl-sigmet"}
    finally:
        shutdown_scheduler(scheduler)
    disabled = settings.model_copy(update={"etl_enabled": False})
    assert start_scheduler(runner, disabled) is None
