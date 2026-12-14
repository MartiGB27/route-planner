"""Failure scenarios (N1), as automated checks of what the demo shows by hand.

1. An external source goes down: the ETL run fails without breaking anything,
   /health reports the source as degraded, and the analytics keep answering
   from stored data, flagged as stale once it is old.
2. The database goes down: /health answers 503 and the data endpoints give a
   clear 503 instead of hanging or crashing.
"""

from datetime import datetime, timedelta, timezone

import httpx
import pytest
import respx
from fastapi.testclient import TestClient
from pymongo.errors import ServerSelectionTimeoutError

from app.auth.store import MemoryUserStore
from app.core.config import Settings
from app.data.models import Airport, MetarObservation
from app.data.store import MemoryStore
from app.etl.config import EtlSettings
from app.main import create_app

AW = "https://aw.test/api/site"
ADMIN = {"email": "admin@test.dev", "password": "admin-password-123"}


def build(store):
    settings = Settings(_env_file=None, app_env="test", jwt_secret="t" * 40,
                        admin_email=ADMIN["email"], admin_password=ADMIN["password"])
    etl = EtlSettings(_env_file=None, etl_enabled=False, aviationweather_base_url=AW,
                      etl_airports="BCN,MAD", http_max_attempts=2, http_backoff_base=0,
                      stale_after_min=90)
    return create_app(settings, etl, store=store, user_store=MemoryUserStore())


def login(client):
    token = client.post("/auth/login", json=ADMIN).json()["access_token"]
    client.headers["Authorization"] = f"Bearer {token}"


async def seed(store, metar_age_minutes):
    now = datetime.now(timezone.utc)
    await store.upsert([
        Airport(iata="BCN", icao="LEBL", name="BCN", country_code="ES", latitude=41.3,
                longitude=2.08, size="large", fetched_at=now),
        Airport(iata="MAD", icao="LEMD", name="MAD", country_code="ES", latitude=40.47,
                longitude=-3.56, size="large", fetched_at=now),
        MetarObservation(icao="LEBL", obs_time=now - timedelta(minutes=metar_age_minutes),
                         flight_category="VFR", wind_speed_kt=5, raw="METAR LEBL",
                         fetched_at=now - timedelta(minutes=metar_age_minutes)),
    ])


@respx.mock
def test_source_down_keeps_serving_stored_data():
    store = MemoryStore()
    app = build(store)
    with TestClient(app) as client:
        login(client)
        client.portal.call(seed, store, 120)  # last METAR is 2 h old
        metar_feed = respx.get(f"{AW}/metar").mock(return_value=httpx.Response(200, json=[]))
        assert client.portal.call(app.state.runner.run_now, "metar", "test").status == "success"

        metar_feed.mock(side_effect=httpx.ConnectError("aviationweather unreachable"))
        failed = client.portal.call(app.state.runner.run_now, "metar", "test")
        assert failed.status == "failed" and "connection error" in failed.errors[-1]

        health = client.get("/health").json()
        assert health["status"] == "degraded"
        assert health["sources"]["metar"]["status"] == "degraded"

        briefing = client.get("/analytics/routes/BCN/MAD/briefing")
        assert briefing.status_code == 200  # still answered, from the database
        quality = briefing.json()["data_quality"]
        assert quality["stale"] and any(i["stale"] and i["about"] == "METAR LEBL" for i in quality["items"])


class DownStore(MemoryStore):
    """A store whose database stopped answering."""

    async def ping(self):
        raise ServerSelectionTimeoutError("no primary available")

    async def get_airport(self, iata):
        raise ServerSelectionTimeoutError("no primary available")


def test_database_down_gives_503_not_500():
    with TestClient(build(DownStore())) as client:
        login(client)
        health = client.get("/health")
        assert health.status_code == 503 and health.json()["database"]["status"] == "down"
        briefing = client.get("/analytics/routes/BCN/MAD/briefing")
        assert briefing.status_code == 503
        assert briefing.json()["error"]["code"] == "database_unavailable"
