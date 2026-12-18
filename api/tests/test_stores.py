"""Contract tests: every Store and UserStore must behave the same.

They always run against the in-memory stores. To run them against MongoDB too:

    MONGODB_TEST_URL="mongodb://localhost:27017/?directConnection=true" python -m pytest tests/test_stores.py

Each MongoDB test uses a throwaway database that is dropped afterwards.
"""

import os
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from app.auth.models import RefreshToken, User
from app.auth.store import DuplicateEmailError, MemoryUserStore
from app.data.models import Airport, EtlRun, MetarObservation, SourceStatus
from app.data.store import MemoryStore

MONGODB_TEST_URL = os.environ.get("MONGODB_TEST_URL")
BACKENDS = ["memory", pytest.param("mongodb", marks=pytest.mark.skipif(
    not MONGODB_TEST_URL, reason="set MONGODB_TEST_URL to test MongoDB"))]

T0 = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


@pytest.fixture(params=BACKENDS)
async def stores(request):
    if request.param == "memory":
        yield MemoryStore(), MemoryUserStore()
        return
    from app.data.mongo import MongoStore, MongoUserStore, create_client

    client = create_client(MONGODB_TEST_URL, timeout_ms=3000)
    name = f"route_planner_test_{uuid.uuid4().hex[:8]}"
    database = client[name]
    store, user_store = MongoStore(database), MongoUserStore(database)
    await store.init()
    await user_store.init()
    try:
        yield store, user_store
    finally:
        await client.drop_database(name)
        await client.close()


@pytest.fixture
def store(stores):
    return stores[0]


@pytest.fixture
def users(stores):
    return stores[1]


def metar(hour, wind=10, fetched=T0):
    return MetarObservation(icao="LEBL", obs_time=T0.replace(hour=hour), wind_speed_kt=wind,
                            raw=f"METAR LEBL {hour}", fetched_at=fetched)


def run(source, status, minutes=0):
    return EtlRun(run_id=uuid.uuid4().hex, source=source, status=status,
                  triggered_by="test", created_at=T0 + timedelta(minutes=minutes))


def user(email, role="user", minutes=0):
    at = T0 + timedelta(minutes=minutes)
    return User(id=uuid.uuid4().hex, email=email, name="N", role=role, password_hash="h",
                created_at=at, updated_at=at)


# --- data ---------------------------------------------------------------------

async def test_upsert_counts_only_new_or_changed(store):
    assert await store.upsert([metar(10), metar(11)]) == 2
    later = T0 + timedelta(minutes=30)
    assert await store.upsert([metar(10, fetched=later), metar(11, fetched=later)]) == 0
    assert await store.upsert([metar(11, wind=25)]) == 1  # a correction is a change


async def test_latest_and_series(store):
    await store.upsert([metar(9), metar(11), metar(10)])
    assert (await store.latest_metar("lebl")).obs_time.hour == 11
    series = await store.metar_series("LEBL", T0.replace(hour=10), T0.replace(hour=11))
    assert [m.obs_time.hour for m in series] == [10, 11]
    assert series[0].obs_time.tzinfo is not None  # datetimes come back in UTC


async def test_airports_by_country_and_raw_listing(store):
    await store.upsert([
        Airport(iata="MAD", icao="LEMD", name="M", country_code="ES", latitude=40, longitude=-3, fetched_at=T0),
        Airport(iata="CDG", icao="LFPG", name="C", country_code="FR", latitude=49, longitude=2, fetched_at=T0),
    ])
    assert [a.iata for a in await store.list_airports("es")] == ["MAD"]
    assert (await store.get_airport("mad")).icao == "LEMD"
    items, total = await store.list_records("airports", page=1, limit=1)
    assert total == 2 and len(items) == 1


# --- ETL runs and health ------------------------------------------------------------

async def test_runs_last_active_and_history(store):
    old, active = run("metar", "success", 0), run("metar", "running", 5)
    await store.save_run(old)
    await store.save_run(active)
    await store.save_run(run("taf", "queued", 9))
    assert (await store.last_run("metar")).run_id == active.run_id
    assert (await store.active_run("metar")).run_id == active.run_id
    page, total = await store.list_runs("metar", page=2, limit=1)
    assert total == 2 and page[0].run_id == old.run_id


async def test_interrupted_runs_are_failed_at_startup(store):
    await store.save_run(run("metar", "running"))
    await store.save_run(run("taf", "queued"))
    assert await store.fail_interrupted_runs(T0) == 2
    assert await store.active_run("metar") is None
    assert "interrupted" in (await store.last_run("taf")).errors[-1]


async def test_source_status_round_trip(store):
    await store.save_status(SourceStatus(source="metar", last_success_at=T0))
    assert (await store.get_status("metar")).last_success_at == T0
    assert [s.source for s in await store.all_statuses()] == ["metar"]
    assert await store.ping()


# --- users --------------------------------------------------------------------

async def test_users_email_unique_and_lookup(users):
    ana = user("ana@test.dev")
    await users.add_user(ana)
    assert (await users.get_user_by_email("ANA@test.dev".lower())).id == ana.id
    with pytest.raises(DuplicateEmailError):
        await users.add_user(user("ana@test.dev"))


async def test_list_users_skips_deleted_and_counts_admins(users):
    admin, ana, gone = user("a@t.dev", "admin", 0), user("b@t.dev", "user", 1), user("c@t.dev", "user", 2)
    for u in (admin, ana, gone):
        await users.add_user(u)
    await users.save_user(gone.model_copy(update={"deleted_at": T0}))
    page, total = await users.list_users(None, page=1, limit=10)
    assert total == 2 and [u.email for u in page] == ["a@t.dev", "b@t.dev"]
    assert (await users.list_users("user", 1, 10))[1] == 1
    assert await users.count_admins() == 1


async def test_refresh_tokens_revoke_by_family(users):
    future = T0 + timedelta(days=7)
    for h, family in (("h1", "f1"), ("h2", "f1"), ("h3", "f2")):
        await users.save_refresh(RefreshToken(token_hash=h, user_id="u", family_id=family,
                                              created_at=T0, expires_at=future))
    await users.revoke_family("f1", T0)
    assert (await users.get_refresh("h2")).revoked_at is not None
    assert (await users.get_refresh("h3")).revoked_at is None
    await users.revoke_user_tokens("u", T0)
    assert (await users.get_refresh("h3")).revoked_at is not None


async def test_retention_indexes(store):
    if not hasattr(store, "db"):
        pytest.skip("retention is done by MongoDB TTL indexes")
    info = await store.db["metar"].index_information()
    assert info["ttl_obs_time"]["expireAfterSeconds"] == 35 * 86_400
    assert "ttl_valid_to" in await store.db["taf"].index_information()
    store.metar_retention_days = 10  # the setting changed: init() updates the index
    await store.init()
    info = await store.db["metar"].index_information()
    assert info["ttl_obs_time"]["expireAfterSeconds"] == 10 * 86_400


async def test_batch_latest_per_airport(store):
    from app.data.models import Route, TafForecast
    later = T0 + timedelta(minutes=30)
    await store.upsert([metar(10), metar(11),
                        MetarObservation(icao="LEMD", obs_time=T0, raw="METAR LEMD", fetched_at=T0)])
    latest = await store.latest_metars(["lebl", "LEMD", "LEZG"])
    assert set(latest) == {"LEBL", "LEMD"} and latest["LEBL"].obs_time.hour == 11
    for issue in (T0, later):
        await store.upsert([TafForecast(icao="LEBL", issue_time=issue, valid_from=issue,
                                        valid_to=issue + timedelta(hours=24), raw="TAF", periods=[], fetched_at=issue)])
    assert (await store.latest_tafs(["LEBL"]))["LEBL"].issue_time == later
    assert await store.latest_tafs([]) == {}
    await store.upsert([Route(origin="BCN", dest="MAD", distance_km=484, fetched_at=T0),
                        Route(origin="MAD", dest="BCN", distance_km=484, fetched_at=T0)])
    assert list(await store.routes_from("bcn")) == ["MAD"]
