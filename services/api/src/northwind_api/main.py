"""FastAPI application factory.

Run locally: uv run uvicorn --factory northwind_api.main:create_app --reload
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from redis.asyncio import Redis

from northwind_api import __version__
from northwind_api.config import Settings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.errors import install_error_handlers
from northwind_api.routes import health, sessions, threads
from northwind_api.state import AppState


def create_app(settings: Settings | None = None) -> FastAPI:
    """Builds the app. Settings are read from the environment unless given (tests)."""
    settings = settings or Settings()
    # No-op if logging is already configured (for example by a test runner).
    logging.basicConfig(
        level=settings.log_level,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        engine = create_engine(settings.database_url)
        redis = Redis.from_url(settings.redis_url.get_secret_value())
        app.state.resources = AppState(
            settings=settings,
            engine=engine,
            session_factory=create_session_factory(engine),
            redis=redis,
        )
        try:
            yield
        finally:
            await redis.aclose()
            await engine.dispose()

    app = FastAPI(title="Northwind API", version=__version__, lifespan=lifespan)
    install_error_handlers(app)
    # Explicit origins only (validated in Settings). No credentials mode: clients
    # authenticate with a bearer token, not cookies (ADR 0001).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["Authorization", "Content-Type"],
        allow_credentials=False,
    )
    app.include_router(health.router)
    app.include_router(sessions.router)
    app.include_router(threads.router)
    return app
