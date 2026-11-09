"""FastAPI application factory.

Run locally: uv run uvicorn --factory northwind_backoffice.main:create_app --port 8001
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from redis.asyncio import Redis

from northwind_backoffice import __version__
from northwind_backoffice.auth import TokenVerifier
from northwind_backoffice.config import Settings
from northwind_backoffice.db import create_engine, create_session_factory
from northwind_backoffice.errors import install_error_handlers
from northwind_backoffice.faults import FaultInjector, inject_before_handler
from northwind_backoffice.routes import admin, agent, faults, health
from northwind_backoffice.state import AppState


def create_app(settings: Settings | None = None) -> FastAPI:
    """Builds the app. Settings are read from the environment unless given (tests)."""
    settings = settings or Settings()
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        redis = (
            Redis.from_url(settings.redis_url.get_secret_value())
            if settings.fault_injection_enabled and settings.redis_url is not None
            else None
        )
        app.state.resources = AppState(
            settings=settings,
            engine=engine,
            session_factory=create_session_factory(engine),
            tokens=TokenVerifier(
                settings.agent_token, settings.admin_token, settings.provisioner_token
            ),
            redis=redis,
            faults=FaultInjector(redis, settings.fault_max_hang_seconds) if redis else None,
        )
        try:
            yield
        finally:
            if redis is not None:
                await redis.aclose()
            await engine.dispose()

    # No CORS middleware: only other services call the backoffice, never browsers.
    app = FastAPI(title="Northwind Backoffice", version=__version__, lifespan=lifespan)
    install_error_handlers(app)
    app.include_router(health.router)
    if settings.fault_injection_enabled:
        # The hook and the control routes exist only when enabled: with the switch
        # off, no fault code is reachable from any request.
        app.include_router(agent.router, dependencies=[Depends(inject_before_handler)])
        app.include_router(faults.router)
    else:
        app.include_router(agent.router)
    app.include_router(admin.router)
    if settings.admin_reset_enabled:
        # Not mounted otherwise, so the route does not exist (404) rather than
        # existing and refusing: no code path can wipe data unless enabled.
        app.include_router(admin.reset_router)
    return app
