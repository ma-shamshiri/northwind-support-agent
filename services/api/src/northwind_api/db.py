"""Database engine construction."""

from pydantic import SecretStr
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine


def create_engine(database_url: SecretStr) -> AsyncEngine:
    return create_async_engine(
        database_url.get_secret_value(),
        # Tests each pooled connection before use, so the app recovers by itself
        # after a Postgres restart instead of failing one request per stale connection.
        pool_pre_ping=True,
        # Keeps bound parameters (token hashes, password hashes, message content)
        # out of SQL error messages and therefore out of logs.
        hide_parameters=True,
    )
