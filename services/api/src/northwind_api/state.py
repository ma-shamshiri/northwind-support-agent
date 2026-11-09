"""Long-lived resources created at startup and shared by all requests."""

from dataclasses import dataclass
from typing import cast

from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from northwind_api.config import Settings


@dataclass(frozen=True)
class AppState:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis


def get_state(request: Request) -> AppState:
    # app.state is untyped; the lifespan in main.py is the only writer.
    return cast(AppState, request.app.state.resources)
