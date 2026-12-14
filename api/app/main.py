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
from app.auth.router import router as auth_router
from app.auth.service import AuthService
from app.auth.store import MemoryUserStore, UserStore
from app.core.config import Settings, get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.core.usage import UsageStats
from app.data.store import MemoryStore, Store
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
"""


def create_app(
    settings: Settings | None = None,
    etl_settings: EtlSettings | None = None,
    store: Store | None = None,
    user_store: UserStore | None = None,
) -> FastAPI:
    settings = settings or get_settings()
    etl_settings = etl_settings or get_etl_settings()
    store = store or MemoryStore()
    user_store = user_store or MemoryUserStore()

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        configure_logging(settings.log_level)
        if settings.weak_secret:
            logger.warning("JWT_SECRET is weak or default: set a random one (openssl rand -hex 32)")
        admin_password = settings.admin_password.get_secret_value() if settings.admin_password else None
        await app.state.auth.seed_admin(settings.admin_email, admin_password)
        scheduler = start_scheduler(app.state.runner, etl_settings)
        logger.info("api started", extra={"env": settings.app_env})
        yield
        shutdown_scheduler(scheduler)
        logger.info("api stopped")

    app = FastAPI(title="Route Planner API", version="0.1.0", description=DESCRIPTION, lifespan=lifespan)

    app.state.settings = settings
    app.state.etl_settings = etl_settings
    app.state.store = store
    app.state.user_store = user_store
    app.state.auth = AuthService(user_store, settings)
    app.state.runner = build_runner(store, etl_settings)
    app.state.usage = UsageStats()

    install_error_handlers(app)
    app.add_middleware(RequestContextMiddleware, usage=app.state.usage)
    app.add_middleware(  # added last, so it is the outermost layer
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_methods=["GET", "POST", "PUT", "DELETE"],
        allow_headers=["Authorization", "Content-Type", REQUEST_ID_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )

    for router in (health_router, auth_router, users_router, etl_router, admin_router):
        app.include_router(router)
    return app
