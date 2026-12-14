"""ETL and external-call settings, read from environment variables.

The names match .env.example. When core/config.py exists, these fields can
move there; the ETL only needs an object with the same attributes.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict

from app.clients.airportmiles import DEFAULT_BASE_URL as AIRPORTMILES_URL
from app.clients.aviationweather import DEFAULT_BASE_URL as AVIATIONWEATHER_URL


def _split(value: str) -> list[str]:
    return [item.strip().upper() for item in value.split(",") if item.strip()]


class EtlSettings(BaseSettings):
    # .env at the repository root when running from api/, or in the current folder.
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    airportmiles_base_url: str = AIRPORTMILES_URL
    aviationweather_base_url: str = AVIATIONWEATHER_URL

    http_timeout_seconds: float = 10
    http_max_attempts: int = 3
    http_backoff_base: float = 1
    http_max_backoff: float = 30
    http_request_delay_seconds: float = 0.5  # pause between calls to one source

    circuit_failure_threshold: int = 3  # failed calls in a row before pausing a source
    circuit_reset_seconds: int = 300  # pause length before one trial call

    etl_enabled: bool = True
    etl_country: str = "spain"
    etl_airports: str = "BCN,MAD,PMI,AGP,ALC,VLC,SVQ,BIO,IBZ,MAH,LPA,TFS,TFN,ACE,FUE,SCQ,GRO,REU"
    etl_routes: str = "BCN-MAD,BCN-PMI,MAD-PMI,MAD-LPA,BCN-AGP,MAD-AGP,BCN-SVQ,MAD-TFN"
    etl_firs: str = "LECB,LECM,GCCC"

    etl_metar_interval_min: int = 30
    etl_taf_interval_min: int = 180
    etl_sigmet_interval_min: int = 60
    etl_airports_interval_h: int = 24

    stale_after_min: int = 90

    @property
    def airports(self) -> list[str]:
        return _split(self.etl_airports)

    @property
    def routes(self) -> list[tuple[str, str]]:
        pairs = []
        for item in _split(self.etl_routes):
            origin, _, dest = item.partition("-")
            if origin and dest:
                pairs.append((origin, dest))
        return pairs

    @property
    def firs(self) -> list[str]:
        return _split(self.etl_firs)

    def retry_options(self) -> dict:
        """Keyword arguments for the API clients."""
        return {
            "max_attempts": self.http_max_attempts,
            "backoff_base": self.http_backoff_base,
            "max_backoff": self.http_max_backoff,
        }


@lru_cache
def get_etl_settings() -> EtlSettings:
    return EtlSettings()
