"""ETL 'airports': airportmiles.com country list, airport details and routes.

The data changes slowly, so it runs once a day. It makes one call for the
country, one per configured airport and one per configured route, with a
pause between calls to respect the source.
"""

from __future__ import annotations

import asyncio
from typing import Any

import httpx

from app.clients.airportmiles import AirportMilesClient
from app.clients.errors import ExternalAPIError, TransientError
from app.data.models import Airport, Record
from app.etl.base import BaseETL, RunContext
from app.etl.transform.airports import (
    normalize_airport,
    normalize_country_airports,
    normalize_route,
)

# After this many transient failures in a row the source is taken as down,
# instead of waiting for every remaining call to time out.
MAX_CONSECUTIVE_TRANSIENT = 3


class AirportsETL(BaseETL):
    source = "airports"

    async def extract(self, ctx: RunContext, http: httpx.AsyncClient) -> list[tuple[str, dict]]:
        client = AirportMilesClient(
            http, self.settings.airportmiles_base_url, breaker=self.breaker("airportmiles"),
            **self.settings.retry_options(),
        )
        calls: list[tuple[str, str, Any]] = [
            ("country", self.settings.etl_country, lambda: client.get_country(self.settings.etl_country))
        ]
        calls += [
            ("airport", iata, lambda iata=iata: client.get_airport(iata))
            for iata in self.settings.airports
        ]
        calls += [
            ("route", f"{o}-{d}", lambda o=o, d=d: client.get_route(o, d))
            for o, d in self.settings.routes
        ]

        items: list[tuple[str, dict]] = []
        consecutive_transient = 0
        last_error: ExternalAPIError | None = None
        for index, (kind, name, call) in enumerate(calls):
            if index:
                await asyncio.sleep(self.settings.http_request_delay_seconds)
            try:
                items.append((kind, await call()))
                consecutive_transient = 0
            except ValueError as exc:  # invalid code in the settings
                ctx.error(f"{kind} {name}: {exc}")
            except ExternalAPIError as exc:
                last_error = exc
                ctx.error(f"{kind} {name}: {exc}")
                if isinstance(exc, TransientError):
                    consecutive_transient += 1
                    if consecutive_transient >= MAX_CONSECUTIVE_TRANSIENT:
                        ctx.error("source looks down: remaining calls skipped")
                        break

        if not items and last_error is not None:
            raise last_error  # nothing fetched: the run failed
        return items

    def transform(self, raw: list[tuple[str, dict]], ctx: RunContext) -> list[Record]:
        airports: dict[str, Airport] = {}
        routes: list[Record] = []

        # Country entries first, then details: a detailed record (with runways)
        # replaces the light one, so each airport is written once per run.
        for kind, data in sorted(raw, key=lambda item: item[0] != "country"):
            try:
                if kind == "country":
                    records, errors = normalize_country_airports(data, ctx.fetched_at)
                    for error in errors:
                        ctx.error(f"country: {error}")
                    airports.update({a.iata: a for a in records})
                elif kind == "airport":
                    airport = normalize_airport(data, ctx.fetched_at)
                    airports[airport.iata] = airport
                elif kind == "route":
                    routes.append(normalize_route(data, ctx.fetched_at))
            except (ValueError, TypeError, AttributeError, KeyError) as exc:
                ctx.error(f"{kind}: {exc}")

        return [*airports.values(), *routes]
