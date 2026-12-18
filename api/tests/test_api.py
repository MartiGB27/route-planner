"""API tests: auth, users, ETL endpoints, health, error format and logging.

FastAPI's TestClient runs the app in memory; the ETL scheduler is off and
the external APIs are never called.
"""

import json
import logging

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.core.logging import JsonFormatter
from app.etl.config import EtlSettings
from app.main import create_app

ADMIN = {"email": "admin@test.dev", "password": "admin-password-123"}


@pytest.fixture
def client():
    settings = Settings(
        _env_file=None, app_env="test", jwt_secret="t" * 40,
        admin_email=ADMIN["email"], admin_password=ADMIN["password"],
        cors_origins="http://localhost:5173",
    )
    etl_settings = EtlSettings(_env_file=None, etl_enabled=False)
    with TestClient(create_app(settings, etl_settings)) as test_client:
        yield test_client


def login(client, email, password):
    response = client.post("/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def bearer(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def register(client, email="ana@test.dev", password="ana-password-1", **extra):
    return client.post("/auth/register", json={"email": email, "name": "Ana", "password": password, **extra})


@pytest.fixture
def admin(client):
    return login(client, **ADMIN)


@pytest.fixture
def ana(client):
    user = register(client).json()
    return user | login(client, "ana@test.dev", "ana-password-1")


# --- auth ---------------------------------------------------------------------

def test_register_creates_user_role(client):
    response = register(client)
    assert response.status_code == 201
    assert response.json()["role"] == "user"
    assert "password" not in response.text and "password_hash" not in response.text


def test_register_duplicate_email_is_409(client):
    register(client)
    assert register(client, email="ANA@test.dev").status_code == 409


def test_register_invalid_input_is_400_with_common_format(client):
    response = register(client, email="not-an-email", password="short")
    assert response.status_code == 400
    error = response.json()["error"]
    assert error["code"] == "invalid_request"
    assert {d["field"] for d in error["details"]} == {"email", "password"}
    assert error["request_id"] == response.headers["X-Request-ID"]


def test_only_admin_can_create_admin(client, admin, ana):
    assert register(client, email="x@test.dev", role="admin").status_code == 403
    assert client.post("/auth/register", headers=bearer(ana), json={
        "email": "y@test.dev", "name": "Y", "password": "y-password-1", "role": "admin"}).status_code == 403
    created = client.post("/auth/register", headers=bearer(admin), json={
        "email": "z@test.dev", "name": "Z", "password": "z-password-1", "role": "admin"})
    assert created.status_code == 201 and created.json()["role"] == "admin"


def test_login_returns_tokens_expiry_and_role(admin):
    assert admin["role"] == "admin"
    assert admin["token_type"] == "bearer" and admin["expires_in"] == 15 * 60
    assert admin["access_token"] and admin["refresh_token"]


def test_wrong_email_and_wrong_password_are_indistinguishable(client, ana):
    wrong_email = client.post("/auth/login", json={"email": "nobody@test.dev", "password": "ana-password-1"})
    wrong_password = client.post("/auth/login", json={"email": "ana@test.dev", "password": "wrong-password"})
    assert wrong_email.status_code == wrong_password.status_code == 401
    strip = lambda r: {k: v for k, v in r.json()["error"].items() if k != "request_id"}
    assert strip(wrong_email) == strip(wrong_password)


def test_refresh_rotates_and_reuse_ends_the_session(client, ana):
    new = client.post("/auth/refresh", json={"refresh_token": ana["refresh_token"]})
    assert new.status_code == 200
    assert new.json()["refresh_token"] != ana["refresh_token"]
    # Reusing the old token is refused and also revokes the new one.
    assert client.post("/auth/refresh", json={"refresh_token": ana["refresh_token"]}).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": new.json()["refresh_token"]}).status_code == 401


def test_logout_invalidates_refresh_token(client, ana):
    assert client.post("/auth/logout", json={"refresh_token": ana["refresh_token"]}).status_code == 204
    assert client.post("/auth/refresh", json={"refresh_token": ana["refresh_token"]}).status_code == 401
    assert client.post("/auth/logout", json={"refresh_token": ana["refresh_token"]}).status_code == 401


def test_protected_endpoint_needs_a_valid_token(client, ana):
    assert client.get(f"/users/{ana['id']}").status_code == 401
    bad = client.get(f"/users/{ana['id']}", headers={"Authorization": "Bearer not.a.jwt"})
    assert bad.status_code == 401 and bad.json()["error"]["code"] == "invalid_token"


# --- users --------------------------------------------------------------------

def test_user_sees_own_profile_only(client, admin, ana):
    assert client.get(f"/users/{ana['id']}", headers=bearer(ana)).status_code == 200
    assert client.get(f"/users/{admin['user_id']}", headers=bearer(ana)).status_code == 403
    assert client.get("/users/does-not-exist", headers=bearer(ana)).status_code == 403  # no probing
    assert client.get(f"/users/{ana['id']}", headers=bearer(admin)).status_code == 200
    assert client.get("/users/does-not-exist", headers=bearer(admin)).status_code == 404


def test_partial_update_and_password_change(client, ana):
    response = client.put(f"/users/{ana['id']}", headers=bearer(ana), json={"name": "Ana M."})
    assert response.status_code == 200 and response.json()["name"] == "Ana M."
    assert client.put(f"/users/{ana['id']}", headers=bearer(ana), json={}).status_code == 400
    assert client.put(f"/users/{ana['id']}", headers=bearer(ana), json={"role": "admin"}).status_code == 400
    client.put(f"/users/{ana['id']}", headers=bearer(ana), json={"password": "new-password-9"})
    assert login(client, "ana@test.dev", "new-password-9")["role"] == "user"


def test_soft_delete_blocks_login_and_tokens(client, ana):
    assert client.delete(f"/users/{ana['id']}", headers=bearer(ana)).status_code == 204
    assert client.post("/auth/login", json={"email": "ana@test.dev", "password": "ana-password-1"}).status_code == 401
    assert client.get(f"/users/{ana['id']}", headers=bearer(ana)).status_code == 401
    assert client.post("/auth/refresh", json={"refresh_token": ana["refresh_token"]}).status_code == 401


def test_list_users_is_admin_only_paginated_and_filtered(client, admin, ana):
    assert client.get("/users", headers=bearer(ana)).status_code == 403
    page = client.get("/users?page=1&limit=1&role=user", headers=bearer(admin)).json()
    assert page["total"] == 1 and page["items"][0]["email"] == "ana@test.dev"
    assert client.get("/users?limit=500", headers=bearer(admin)).status_code == 400


def test_role_change_and_last_admin_protection(client, admin, ana):
    assert client.put(f"/users/{ana['id']}/role", headers=bearer(ana), json={"role": "admin"}).status_code == 403
    promoted = client.put(f"/users/{ana['id']}/role", headers=bearer(admin), json={"role": "admin"})
    assert promoted.json()["role"] == "admin"
    client.put(f"/users/{ana['id']}/role", headers=bearer(admin), json={"role": "user"})
    last = client.put(f"/users/{admin['user_id']}/role", headers=bearer(admin), json={"role": "user"})
    assert last.status_code == 400 and last.json()["error"]["code"] == "last_admin"


# --- ETL endpoints, health, admin -------------------------------------------------------

def test_etl_endpoints_are_admin_only(client, ana):
    assert client.post("/etl/metar/run", headers=bearer(ana)).status_code == 403
    assert client.get("/etl/metar/history", headers=bearer(ana)).status_code == 403


def test_etl_run_returns_202_and_appears_in_history(client, admin):
    response = client.post("/etl/metar/run", headers=bearer(admin))
    assert response.status_code == 202
    run_id = response.json()["run_id"]
    history = client.get("/etl/metar/history", headers=bearer(admin)).json()
    assert history["items"][0]["run_id"] == run_id
    # No airports stored yet, so this run fails, without breaking the API.
    result = client.get("/etl/metar/results", headers=bearer(admin)).json()
    assert result["status"] in ("queued", "running", "failed")


def test_etl_unknown_source_and_no_runs(client, admin):
    assert client.post("/etl/weather/run", headers=bearer(admin)).status_code == 404
    assert client.get("/etl/taf/results", headers=bearer(admin)).json()["error"]["code"] == "no_runs"


def test_health_lists_sources(client):
    body = client.get("/health").json()
    assert body["database"]["status"] == "ok"
    assert set(body["sources"]) == {"airports", "metar", "taf", "sigmet"}
    assert body["sources"]["metar"]["status"] == "unknown"


def test_usage_statistics_count_requests_per_endpoint_and_user(client, admin, ana):
    client.get(f"/users/{ana['id']}", headers=bearer(ana))
    client.get("/users/x", headers=bearer(ana))  # 403
    usage = client.get("/admin/usage", headers=bearer(admin)).json()
    endpoint = next(e for e in usage["by_endpoint"] if e["endpoint"] == "GET /users/{user_id}")
    assert endpoint["requests"] == 2 and endpoint["errors"] == 1
    assert any(u["user_id"] == ana["id"] for u in usage["by_user"])
    assert client.get("/admin/usage", headers=bearer(ana)).status_code == 403


def test_raw_data_endpoint(client, admin):
    body = client.get("/admin/data/metar", headers=bearer(admin)).json()
    assert body["total"] == 0 and body["items"] == []
    assert client.get("/admin/data/passwords", headers=bearer(admin)).status_code == 400


# --- request id, CORS, logs -------------------------------------------------------------

def test_request_id_is_kept_or_generated(client):
    assert client.get("/health", headers={"X-Request-ID": "abc-123"}).headers["X-Request-ID"] == "abc-123"
    assert len(client.get("/health").headers["X-Request-ID"]) == 32


def test_cors_allows_only_the_ui_origin(client):
    ok = client.options("/health", headers={"Origin": "http://localhost:5173", "Access-Control-Request-Method": "GET"})
    bad = client.options("/health", headers={"Origin": "http://evil.test", "Access-Control-Request-Method": "GET"})
    assert ok.headers.get("access-control-allow-origin") == "http://localhost:5173"
    assert "access-control-allow-origin" not in bad.headers


def test_json_logs_mask_secrets():
    record = logging.LogRecord("t", logging.INFO, __file__, 1, "login", None, None)
    record.password = "hunter2"
    record.payload = {"refresh_token": "abc", "email": "a@b.c"}
    line = json.loads(JsonFormatter().format(record))
    assert line["password"] == "***" and line["payload"]["refresh_token"] == "***"
    assert line["payload"]["email"] == "a@b.c" and "request_id" in line


async def test_seed_admin_never_overwrites_and_warns(caplog):
    from app.auth.service import AuthService
    from app.auth.store import MemoryUserStore
    from app.core.security import verify_password

    store = MemoryUserStore()
    auth = AuthService(store, Settings(_env_file=None, jwt_secret="t" * 40))
    await auth.seed_admin("boss@test.dev", "first-password-1")
    with caplog.at_level(logging.WARNING):
        await auth.seed_admin("boss@test.dev", "second-password-2")
    assert "ADMIN_PASSWORD differs" in caplog.text
    stored = await store.get_user_by_email("boss@test.dev")
    assert verify_password(stored.password_hash, "first-password-1")
