"""Client for airportmiles.com (airports, routes, countries)."""

from __future__ import annotations

import re
from typing import Any

import httpx

from app.clients.base import request_json
from app.clients.errors import PermanentError

SOURCE = "airportmiles"
DEFAULT_BASE_URL = "https://airportmiles.com/api/v1"

_IATA = re.compile(r"^[A-Za-z]{3}$")
_COUNTRY_SLUG = re.compile(r"^[a-z]+(-[a-z]+)*$")


def _iata(code: str) -> str:
    """Validate an IATA code and return it in the lower case the URLs use."""
    if not isinstance(code, str) or not _IATA.match(code):
        raise ValueError(f"invalid IATA code: {code!r}")
    return code.lower()


def _country_slug(slug: str) -> str:
    slug = slug.strip().lower() if isinstance(slug, str) else ""
    if not _COUNTRY_SLUG.match(slug):
        raise ValueError(f"invalid country slug: {slug!r}")
    return slug


class AirportMilesClient:
    """Builds airportmiles.com URLs; all HTTP rules live in request_json()."""

    def __init__(
        self,
        http: httpx.AsyncClient,
        base_url: str = DEFAULT_BASE_URL,
        breaker: Any = None,
        **retry_options: Any,
    ) -> None:
        self._http = http
        self._breaker = breaker  # optional CircuitBreaker shared by all calls to this source
        self._base_url = base_url.rstrip("/")
        self._retry_options = retry_options  # max_attempts, backoff_base, max_backoff

    async def _get(self, path: str) -> dict:
        url = f"{self._base_url}/{path}"
        data = await request_json(self._http, url, source=SOURCE, breaker=self._breaker, **self._retry_options)
        if not isinstance(data, dict):
            raise PermanentError(SOURCE, "expected a JSON object", url=url)
        return data

    async def get_airport(self, iata: str) -> dict:
        """GET /airports/{iata}.json"""
        return await self._get(f"airports/{_iata(iata)}.json")

    async def get_route(self, origin: str, dest: str) -> dict:
        """GET /routes/{origin}-{dest}.json"""
        return await self._get(f"routes/{_iata(origin)}-{_iata(dest)}.json")

    async def get_country(self, slug: str) -> dict:
        """GET /countries/{slug}.json, for example 'spain'."""
        return await self._get(f"countries/{_country_slug(slug)}.json")
