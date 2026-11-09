"""Database engine and per-request sessions for the backoffice's own database."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, Request
from pydantic import SecretStr
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from northwind_backoffice.state import get_state


def create_engine(database_url: SecretStr) -> AsyncEngine:
    return create_async_engine(
        database_url.get_secret_value(),
        # Recovers by itself after a Postgres restart instead of failing one request
        # per stale pooled connection.
        pool_pre_ping=True,
        # Keeps bound parameters out of SQL error messages and therefore out of logs.
        hide_parameters=True,
    )


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False keeps loaded attributes readable after commit, so a
    # route can build its response from the objects it just saved.
    return async_sessionmaker(engine, expire_on_commit=False)


async def _db_session(request: Request) -> AsyncIterator[AsyncSession]:
    """One session per request; anything not committed is rolled back on close."""
    async with get_state(request).session_factory() as session:
        yield session


DbSession = Annotated[AsyncSession, Depends(_db_session)]
