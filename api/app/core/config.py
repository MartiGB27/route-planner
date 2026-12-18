"""API settings from environment variables (names as in .env.example).

The ETL keeps its own settings in app/etl/config.py; both read the same .env.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEFAULT_SECRET = "change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=("../.env", ".env"), extra="ignore")

    app_env: str = "development"  # development, test, production
    log_level: str = "INFO"

    # mongodb://... uses MongoDB; anything else keeps data in memory (lost on restart).
    database_url: str = "memory"
    database_name: str = "route_planner"
    database_timeout_ms: int = 5000
    metar_retention_days: int = 35  # MongoDB deletes older METARs by itself

    jwt_secret: SecretStr = SecretStr(DEFAULT_SECRET)
    jwt_algorithm: str = "HS256"
    access_token_ttl_min: int = 15
    refresh_token_ttl_days: int = 7

    # First admin, created at startup if no account has this email.
    admin_email: str | None = None
    admin_password: SecretStr | None = None

    cors_origins: str = "http://localhost:5173"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def uses_mongodb(self) -> bool:
        return self.database_url.startswith(("mongodb://", "mongodb+srv://"))

    @property
    def weak_secret(self) -> bool:
        secret = self.jwt_secret.get_secret_value()
        return secret == DEFAULT_SECRET or len(secret) < 32

    @model_validator(mode="after")
    def _no_weak_secret_in_production(self) -> "Settings":
        if self.app_env == "production" and self.weak_secret:
            raise ValueError("JWT_SECRET must be set (32+ characters) in production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
