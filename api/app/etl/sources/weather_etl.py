"""ETLs 'metar', 'taf' and 'sigmet': aviationweather.gov.

METAR and TAF ask for all configured airports in one call (ids=A,B,C).
The ICAO codes come from the airports stored by the 'airports' ETL.
"""

from __future__ import annotations

import httpx

from app.clients.aviationweather import AviationWeatherClient
from app.data.models import Record
from app.etl.base import BaseETL, EtlError, RunContext
from app.etl.transform.metar import normalize_metars
from app.etl.transform.sigmet import normalize_sigmets
from app.etl.transform.taf import normalize_tafs


class _WeatherETL(BaseETL):
    def _client(self, http: httpx.AsyncClient) -> AviationWeatherClient:
        return AviationWeatherClient(
            http, self.settings.aviationweather_base_url, breaker=self.breaker("aviationweather"),
            **self.settings.retry_options(),
        )

    async def _icao_codes(self, ctx: RunContext) -> list[str]:
        """ICAO code of each configured airport, from the stored airports."""
        codes = []
        for iata in self.settings.airports:
            airport = await self.store.get_airport(iata)
            if airport and airport.icao:
                codes.append(airport.icao)
            else:
                ctx.error(f"{iata}: ICAO code unknown, airport not loaded yet")
        if not codes:
            raise EtlError("no ICAO codes known: run the 'airports' ETL first")
        return codes

    @staticmethod
    def _report(ctx: RunContext, errors: list[str]) -> None:
        for error in errors:
            ctx.error(error)


class MetarETL(_WeatherETL):
    source = "metar"

    async def extract(self, ctx: RunContext, http: httpx.AsyncClient) -> list[dict]:
        return await self._client(http).get_metar(await self._icao_codes(ctx))

    def transform(self, raw: list[dict], ctx: RunContext) -> list[Record]:
        records, errors = normalize_metars(raw, ctx.fetched_at)
        self._report(ctx, errors)
        return records


class TafETL(_WeatherETL):
    source = "taf"

    async def extract(self, ctx: RunContext, http: httpx.AsyncClient) -> list[dict]:
        return await self._client(http).get_taf(await self._icao_codes(ctx))

    def transform(self, raw: list[dict], ctx: RunContext) -> list[Record]:
        records, errors = normalize_tafs(raw, ctx.fetched_at)
        self._report(ctx, errors)
        return records


class SigmetETL(_WeatherETL):
    """The feed is global: only the configured FIRs are kept."""

    source = "sigmet"

    async def extract(self, ctx: RunContext, http: httpx.AsyncClient) -> list[dict]:
        return await self._client(http).get_sigmet()

    def transform(self, raw: list[dict], ctx: RunContext) -> list[Record]:
        records, errors = normalize_sigmets(raw, ctx.fetched_at, firs=self.settings.firs)
        self._report(ctx, errors)
        return records
