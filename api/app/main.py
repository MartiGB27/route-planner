"""FastAPI application.

Run it with:
    uvicorn app.main:create_app --factory --reload
"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.admin.router import router as admin_router
from app.analytics.router import router as analytics_router
from app.analytics.service import AnalyticsService
from app.auth.router import router as auth_router
from app.auth.service import AuthService
from app.auth.store import MemoryUserStore, UserStore
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.core.usage import UsageStats
from app.data.store import MemoryStore, Store
from app.etl.base import utcnow
from app.etl.config import EtlSettings, get_etl_settings
from app.etl.router import router as etl_router
from app.etl.runner import build_runner
from app.etl.scheduler import shutdown_scheduler, start_scheduler
from app.health import router as health_router
from app.users.router import router as users_router

logger = logging.getLogger(__name__)

DESCRIPTION = """
Flight route planner: airports and routes (airportmiles.com) combined with
aviation weather (aviationweather.gov).

**Authentication:** `POST /auth/login` returns an access token. Send it as
`Authorization: Bearer <token>`. Every response carries an `X-Request-ID`
header; errors use one format: `{"error": {"status", "code", "message",
"details", "request_id"}}`.

**Analytics** read only the stored data, never the external APIs. Each answer
has a `data_quality` block with the age of every piece of data used.

**Risk levels** (a planning aid, not operational criteria):

| Level   | Any of |
|---------|--------|
| severe  | LIFR, thunderstorm, freezing rain or drizzle, hail, funnel cloud, volcanic ash, squall, wind or gusts >= 35 kt |
| caution | IFR, snow, fog, freezing fog, small hail, wind or gusts >= 25 kt, a SIGMET over the route |
| ok      | none of the above |

A TAF change group (TEMPO, PROB) under 40 % probability counts one level lower.

**Flight categories** (FAA), from the cloud ceiling (lowest broken or overcast
layer) and the visibility; the worse of the two decides:

| Category | Ceiling | or visibility |
|----------|---------|---------------|
| LIFR | under 500 ft | under 1 statute mile |
| IFR | under 1,000 ft | under 3 statute miles |
| MVFR | 1,000 to 3,000 ft | 3 to 5 statute miles |
| VFR | above 3,000 ft | above 5 statute miles |

Times are ISO 8601; a time without a zone is read as UTC.
"""


async def _prepare_storage(store: Store, user_store: UserStore, settings: Settings) -> None:
    """Create indexes and close runs a previous process left unfinished.
    If the database is down the API still starts: /health reports it."""
    kind = "mongodb" if settings.uses_mongodb else "memory"
    if kind == "memory":
        logger.warning("DATABASE_URL is not a mongodb:// URL: data is kept in memory only")
    try:
        for part in (store, user_store):
            if hasattr(part, "init"):
                await part.init()
        if closed := await store.fail_interrupted_runs(utcnow()):
            logger.warning("etl runs interrupted by the last restart marked failed", extra={"runs": closed})
        logger.info("storage ready", extra={"database": kind})
    except Exception:
        logger.exception("storage not ready: is the database running?")


def create_app(
    settings: Settings | None = None,
    etl_settings: EtlSettings | None = None,
    store: Store | None = None,
    user_store: UserStore | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    etl_settings = etl_settings or get_etl_settings()
    client = None
    if store is None and user_store is None and settings.uses_mongodb:
        from app.data.mongo import MongoStore, MongoUserStore, create_client

        client = create_client(settings.database_url, settings.database_timeout_ms)
        database = client[settings.database_name]
        store = MongoStore(database, metar_retention_days=settings.metar_retention_days)
        user_store = MongoUserStore(database)
    store = store or MemoryStore()
    user_store = user_store or MemoryUserStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_level)
        await _prepare_storage(store, user_store, settings)
        if settings.weak_secret:
            logger.warning("JWT_SECRET is weak or default: set a random one (openssl rand -hex 32)")
        admin_password = settings.admin_password.get_secret_value() if settings.admin_password else None
        await app.state.auth.seed_admin(settings.admin_email, admin_password)
        scheduler = start_scheduler(app.state.runner, etl_settings)
        logger.info("api started", extra={"env": settings.app_env})
        yield
        shutdown_scheduler(scheduler)
        if client is not None:
            await client.close()
        logger.info("api stopped")

    app = FastAPI(title="Route Planner API", version="0.1.0", description=DESCRIPTION, lifespan=lifespan)

    app.state.settings = settings
    app.state.etl_settings = etl_settings
    app.state.store = store
    app.state.user_store = user_store
    app.state.auth = AuthService(user_store, settings)
    app.state.runner = build_runner(store, etl_settings)
    app.state.usage = UsageStats()
    app.state.analytics = AnalyticsService(store, etl_settings)

    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware, usage=app.state.usage)
    app.add_middleware(  # added last, so it is the outermost layer
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )

    for router in (health_router, auth_router, users_router, etl_router, analytics_router, admin_router):
        app.include_router(router)
    return app
