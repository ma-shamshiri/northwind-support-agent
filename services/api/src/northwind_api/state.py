"""Long-lived resources created at startup and shared by all requests."""

from dataclasses import dataclass
from typing import cast

import httpx
from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from northwind_api.config import Settings
from northwind_api.sandboxes import SandboxProvisioner


@dataclass(frozen=True)
class AppState:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    # One connection pool for every backoffice call, whichever token it carries.
    backoffice_http: httpx.AsyncClient
    sandboxes: SandboxProvisioner


def get_state(request: Request) -> AppState:
    # app.state is untyped; the lifespan in main.py is the only writer.
    return cast(AppState, request.app.state.resources)
