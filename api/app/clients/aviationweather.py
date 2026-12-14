"""Client for aviationweather.gov (METAR, TAF, SIGMET, station and airport info)."""

from __future__ import annotations

import re
from collections.abc import Sequence
from typing import Any

import httpx

from app.clients.base import request_json
from app.clients.errors import PermanentError

SOURCE = "aviationweather"
DEFAULT_BASE_URL = "https://aviationweather.gov/api/site"

_ICAO = re.compile(r"^[A-Za-z]{4}$")


def _icao(code: str) -> str:
    """Validate an ICAO code and return it in upper case."""
    if not isinstance(code, str) or not _ICAO.match(code):
        raise ValueError(f"invalid ICAO code: {code!r}")
    return code.upper()


def _ids(codes: str | Sequence[str]) -> str:
    """One code or a list of codes, as the comma-separated ids parameter."""
    if isinstance(codes, str):
        codes = [codes]
    if not codes:
        raise ValueError("at least one ICAO code is required")
    return ",".join(_icao(code) for code in codes)


class AviationWeatherClient:
    """Builds aviationweather.gov URLs; all HTTP rules live in request_json()."""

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

    async def _get_list(self, product: str, ids: str) -> list[dict]:
        """Every product answers a JSON array, or 204 (None) when there is no data."""
        url = f"{self._base_url}/{product}"
        data = await request_json(
            self._http,
            url,
            source=SOURCE,
            breaker=self._breaker,
            params={"ids": ids, "format": "json"},
            **self._retry_options,
        )
        if data is None:
            return []
        if not isinstance(data, list):
            raise PermanentError(SOURCE, f"{product}: expected a JSON array", url=url)
        return data

    async def get_metar(self, icaos: str | Sequence[str]) -> list[dict]:
        """Latest observation of each station."""
        return await self._get_list("metar", _ids(icaos))

    async def get_taf(self, icaos: str | Sequence[str]) -> list[dict]:
        """Current forecast of each station."""
        return await self._get_list("taf", _ids(icaos))

    async def get_sigmet(self, icao: str = "LEBL") -> list[dict]:
        """Active SIGMETs. The feed is global whatever ids says: filter afterwards."""
        return await self._get_list("sigmet", _ids(icao))

    async def get_station_info(self, icaos: str | Sequence[str]) -> list[dict]:
        return await self._get_list("stationinfo", _ids(icaos))

    async def get_airport_info(self, icaos: str | Sequence[str]) -> list[dict]:
        return await self._get_list("airport", _ids(icaos))
