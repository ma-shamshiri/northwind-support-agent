"""Fixtures for the worker's integration tests: the API schema in a database of their own,
and Redis streams with a key prefix per test.

The database is named after TEST_DATABASE_URL's, with `_worker_test` instead of
`_test`, so no further setting is needed and the API's test database is never touched.
"""

import uuid
from collections.abc import AsyncIterator, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api.db import create_engine as create_async_engine
from northwind_api.db import create_session_factory

_PYPROJECT = Path(__file__).resolve().parents[4] / "pyproject.toml"


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    test_database_url: SecretStr
    redis_url: SecretStr


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        pytest.fail(f"worker integration tests need TEST_DATABASE_URL and REDIS_URL: {exc}")


def _admin(url: URL, *statements: str) -> None:
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            name = conn.dialect.identifier_preparer.quote(url.database or "")
            for statement in statements:
                conn.execute(text(statement.format(name=name)))
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def database_url(test_environment: _TestEnvironment) -> URL:
    base = make_url(test_environment.test_database_url.get_secret_value())
    name = (base.database or "").removesuffix("_test") + "_worker_test"
    url = base.set(database=name)
    _admin(url, "DROP DATABASE IF EXISTS {name} WITH (FORCE)", "CREATE DATABASE {name}")
    config = Config(toml_file=_PYPROJECT)
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    return url


@pytest.fixture
def db_engine(database_url: URL) -> Iterator[Engine]:
    engine = create_engine(database_url)
    with engine.begin() as conn:
        conn.execute(text("TRUNCATE outbox_events, processed_events, notification_deliveries"))
    yield engine
    engine.dispose()


@pytest.fixture
async def sessions(
    database_url: URL, db_engine: Engine
) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_async_engine(SecretStr(database_url.render_as_string(hide_password=False)))
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
async def redis(test_environment: _TestEnvironment) -> AsyncIterator[Redis]:
    client = Redis.from_url(test_environment.redis_url.get_secret_value())
    yield client
    await client.aclose()


@pytest.fixture
async def prefix(redis: Redis) -> AsyncIterator[str]:
    """A stream prefix of this test's own; its keys are deleted afterwards."""
    name = f"test-jobs-{uuid.uuid4().hex[:12]}"
    yield name
    keys = [key async for key in redis.scan_iter(f"{name}:*")]
    if keys:
        await redis.delete(*keys)
