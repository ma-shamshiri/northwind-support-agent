"""FastAPI application factory.

Run locally: uv run uvicorn --factory northwind_backoffice.main:create_app --port 8001
"""

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_backoffice import __version__
from northwind_backoffice.auth import TokenVerifier
from northwind_backoffice.config import Settings
from northwind_backoffice.db import create_engine, create_session_factory
from northwind_backoffice.errors import install_error_handlers
from northwind_backoffice.faults import FaultInjector, inject_before_handler
from northwind_backoffice.idempotency import purge_expired_keys
from northwind_backoffice.routes import admin, agent, faults, health
from northwind_backoffice.state import AppState
from northwind_observability.logs import configure_logging
from northwind_observability.telemetry import (
    TELEMETRY,
    configure_telemetry,
    flush_telemetry,
    instrument_libraries,
)

logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    """Builds the app. Settings are read from the environment unless given (tests)."""
    settings = settings or Settings()
    # Both are no-ops if already configured (a test runner's logging, in-memory
    # telemetry providers installed by tests).
    configure_logging("northwind-backoffice", settings.log_level, settings.log_format)
    configure_telemetry("northwind-backoffice", __version__, settings.otel_exporter_otlp_endpoint)
    instrument_libraries()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        redis = (
            Redis.from_url(settings.redis_url.get_secret_value())
            if settings.fault_injection_enabled and settings.redis_url is not None
            else None
        )
        session_factory = create_session_factory(engine)
        app.state.resources = AppState(
            settings=settings,
            engine=engine,
            session_factory=session_factory,
            tokens=TokenVerifier(
                settings.agent_token, settings.admin_token, settings.provisioner_token
            ),
            redis=redis,
            faults=FaultInjector(redis, settings.fault_max_hang_seconds) if redis else None,
        )
        # The backoffice owns its idempotency keys, so it also deletes the old ones.
        purge = asyncio.create_task(
            _purge_keys_periodically(
                session_factory,
                settings.idempotency_retention_days,
                settings.idempotency_purge_interval_seconds,
            )
        )
        try:
            yield
        finally:
            purge.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await purge
            if redis is not None:
                await redis.aclose()
            await engine.dispose()
            flush_telemetry()

    # No CORS middleware: only other services call the backoffice, never browsers.
    app = FastAPI(
        title="Northwind Backoffice", version=__version__, lifespan=lifespan, telemetry=TELEMETRY
    )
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


async def _purge_keys_periodically(
    sessions: async_sessionmaker[AsyncSession], retention_days: int, interval_seconds: float
) -> None:
    while True:
        try:
            async with sessions() as db:
                purged = await purge_expired_keys(db, retention_days)
            if purged:
                logger.info("purged %s idempotency keys older than %s days", purged, retention_days)
        except Exception:
            # The next run tries again; old keys only lengthen the protection.
            logger.exception("could not purge idempotency keys")
        await asyncio.sleep(interval_seconds)
