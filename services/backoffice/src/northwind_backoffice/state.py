"""Long-lived resources created at startup and shared by all requests."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING, cast

from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from northwind_backoffice.config import Settings

if TYPE_CHECKING:
    # auth.py imports get_state from here; importing TokenVerifier only for type
    # checking avoids a circular import at runtime.
    from northwind_backoffice.auth import TokenVerifier
    from northwind_backoffice.faults import FaultInjector


@dataclass(frozen=True)
class AppState:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    tokens: TokenVerifier
    # Both None unless fault injection is enabled.
    redis: Redis | None
    faults: FaultInjector | None


def get_state(request: Request) -> AppState:
    # app.state is untyped; the lifespan in main.py is the only writer.
    return cast(AppState, request.app.state.resources)
