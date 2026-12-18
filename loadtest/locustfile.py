"""Load test of the platform (N2). Only our own API is called, never the
external sources: the analytics read from MongoDB.

Each simulated user logs in once, then keeps calling:
- the route briefing, with routes chosen at random,
- the country overview and the alternatives (one query per airport: the
  bottleneck to measure before and after the batch-query improvement),
- the active SIGMETs,
- /health.

Run it headless, 60 seconds per load level, and keep the CSV results:

    locust -f loadtest/locustfile.py --host http://localhost:8000 \\
           --headless -u 10 -r 5 -t 60s --csv loadtest/results/u10
    locust -f loadtest/locustfile.py --host http://localhost:8000 \\
           --headless -u 50 -r 10 -t 60s --csv loadtest/results/u50

The account comes from LOADTEST_EMAIL / LOADTEST_PASSWORD, or ADMIN_EMAIL /
ADMIN_PASSWORD in .env.
"""

from __future__ import annotations

import os
import random
from pathlib import Path

from locust import HttpUser, between, events, task

ROUTES = [("BCN", "MAD"), ("MAD", "PMI"), ("BCN", "PMI"), ("MAD", "LPA"),
          ("BCN", "AGP"), ("MAD", "AGP"), ("BCN", "SVQ"), ("MAD", "TFN")]


def _from_env_file(name: str) -> str | None:
    env = Path(__file__).resolve().parent.parent / ".env"
    if env.exists():
        for line in env.read_text().splitlines():
            if line.startswith(f"{name}="):
                return line.split("=", 1)[1].strip().strip('"')
    return None


def credential(name: str) -> str:
    value = os.environ.get(f"LOADTEST_{name}") or os.environ.get(f"ADMIN_{name}") or _from_env_file(f"ADMIN_{name}")
    if not value:
        raise SystemExit(f"Set LOADTEST_{name} or ADMIN_{name} (in the environment or .env)")
    return value


@events.test_start.add_listener
def _check_api(environment, **_):
    print(f"Load test against {environment.host}: routes {', '.join(f'{o}-{d}' for o, d in ROUTES)}")


class PlannerUser(HttpUser):
    wait_time = between(0.5, 2)  # seconds between two requests of one user

    def on_start(self):
        response = self.client.post(
            "/auth/login",
            json={"email": credential("EMAIL"), "password": credential("PASSWORD")},
            name="/auth/login",
        )
        response.raise_for_status()
        self.client.headers["Authorization"] = f"Bearer {response.json()['access_token']}"

    @task(5)
    def route_briefing(self):
        origin, dest = random.choice(ROUTES)
        self.client.get(f"/analytics/routes/{origin}/{dest}/briefing",
                        name="/analytics/routes/{origin}/{dest}/briefing")

    @task(3)
    def country_overview(self):
        self.client.get("/analytics/countries/ES/overview", name="/analytics/countries/{code}/overview")

    @task(2)
    def alternatives(self):
        origin, dest = random.choice(ROUTES)
        self.client.get(f"/analytics/routes/{origin}/{dest}/alternatives?max_distance_km=600",
                        name="/analytics/routes/{origin}/{dest}/alternatives")

    @task(2)
    def active_sigmets(self):
        self.client.get("/analytics/sigmets", name="/analytics/sigmets")

    @task(1)
    def health(self):
        self.client.get("/health", name="/health")
