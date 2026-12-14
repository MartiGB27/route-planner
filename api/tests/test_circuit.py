"""Circuit breaker: the state machine, the HTTP client and the ETL together."""

import httpx
import pytest
import respx
from fastapi.testclient import TestClient

from app.auth.store import MemoryUserStore
from app.clients.base import build_http_client, request_json
from app.clients.circuit import BreakerRegistry, CircuitBreaker, CircuitOpenError
from app.clients.errors import PermanentError, TransientError
from app.core.config import Settings
from app.data.models import Airport
from app.data.store import MemoryStore
from app.etl.config import EtlSettings
from app.etl.runner import build_runner
from app.main import create_app

URL = "https://example.test/data.json"
AW = "https://aw.test/api/site"


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


# --- state machine ---------------------------------------------------------------

def test_opens_after_threshold_and_rejects_calls(clock):
    breaker = CircuitBreaker("src", failure_threshold=3, reset_seconds=60, clock=clock)
    for _ in range(2):
        breaker.before_call()
        breaker.record_failure(TransientError("src", "timeout"))
    assert breaker.state == "closed"
    breaker.before_call()
    breaker.record_failure(TransientError("src", "timeout"))
    assert breaker.state == "open"
    with pytest.raises(CircuitOpenError) as info:
        breaker.before_call()
    assert info.value.retry_after == 60


def test_half_open_lets_one_trial_through(clock):
    breaker = CircuitBreaker("src", failure_threshold=1, reset_seconds=60, clock=clock)
    breaker.record_failure(TransientError("src", "down"))
    clock.now += 61
    breaker.before_call()  # the trial
    assert breaker.state == "half_open"
    with pytest.raises(CircuitOpenError):
        breaker.before_call()  # a second caller waits for the trial
    breaker.record_success()
    assert breaker.state == "closed" and breaker.failures == 0


def test_failed_trial_opens_again(clock):
    breaker = CircuitBreaker("src", failure_threshold=1, reset_seconds=60, clock=clock)
    breaker.record_failure(TransientError("src", "down"))
    clock.now += 61
    breaker.before_call()
    breaker.record_failure(TransientError("src", "still down"))
    assert breaker.state == "open" and breaker.snapshot()["retry_in_seconds"] == 60


# --- with the HTTP client -------------------------------------------------------------

async def call(breaker):
    async with build_http_client() as http:
        return await request_json(http, URL, source="src", max_attempts=1, backoff_base=0, breaker=breaker)


@respx.mock
async def test_open_circuit_stops_calling_the_source(clock):
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    breaker = CircuitBreaker("src", failure_threshold=3, reset_seconds=60, clock=clock)
    for _ in range(3):
        with pytest.raises(TransientError):
            await call(breaker)
    with pytest.raises(CircuitOpenError):
        await call(breaker)
    assert route.call_count == 3  # the fourth call never left the process

    route.mock(return_value=httpx.Response(200, json={"ok": True}))
    clock.now += 61
    assert await call(breaker) == {"ok": True}
    assert breaker.state == "closed"


@respx.mock
async def test_permanent_errors_do_not_open_the_circuit(clock):
    respx.get(URL).mock(return_value=httpx.Response(404))
    breaker = CircuitBreaker("src", failure_threshold=1, clock=clock)
    with pytest.raises(PermanentError):
        await call(breaker)
    assert breaker.state == "closed"  # the source answered; the request was wrong


# --- with the ETL and /health -----------------------------------------------------------

@respx.mock
def test_etl_runs_fail_fast_and_health_shows_the_open_circuit(clock):
    store = MemoryStore()
    etl_settings = EtlSettings(_env_file=None, etl_enabled=False, aviationweather_base_url=AW,
                               etl_airports="BCN", http_max_attempts=1, http_backoff_base=0,
                               circuit_failure_threshold=2, circuit_reset_seconds=300)
    app = create_app(Settings(_env_file=None, app_env="test", jwt_secret="t" * 40),
                     etl_settings, store=store, user_store=MemoryUserStore())
    breakers = BreakerRegistry(2, 300, clock=clock)
    app.state.runner = build_runner(store, etl_settings, breakers=breakers)
    feed = respx.get(f"{AW}/metar").mock(side_effect=httpx.ConnectError("down"))

    with TestClient(app) as client:
        client.portal.call(store.upsert, [Airport(iata="BCN", icao="LEBL", name="BCN", country_code="ES",
                                                  latitude=41.3, longitude=2.08, fetched_at=_now())])
        run = lambda: client.portal.call(app.state.runner.run_now, "metar", "test")  # noqa: E731
        assert run().status == "failed" and run().status == "failed"
        third = run()
        assert third.status == "failed" and "circuit open" in third.errors[-1]
        assert feed.call_count == 2

        health = client.get("/health").json()
        assert health["providers"]["aviationweather"]["circuit"] == "open"
        assert health["status"] == "degraded"


def _now():
    from datetime import datetime, timezone
    return datetime.now(timezone.utc)
