"""Shared fixtures for the api tests.

Unit tests use none of the database fixtures. Integration tests (marker
`integration`) need the local Compose Postgres and Redis, or the CI service
containers, and read TEST_DATABASE_URL and REDIS_URL from the environment or `.env`.

Only one conftest.py exists per member: mypy treats test files as top-level modules,
so a second conftest.py would clash with this one.
"""

import re
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import URL

from northwind_api.config import Settings
from northwind_api.main import create_app

# The fixture drops and recreates this database, so it refuses any name that does
# not look like a disposable test database.
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    test_database_url: SecretStr
    redis_url: SecretStr


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        # Run `uv run pytest -m "not integration"` for unit tests only.
        pytest.fail(f"integration tests need TEST_DATABASE_URL and REDIS_URL: {exc}")


@pytest.fixture(scope="session")
def test_database_url(test_environment: _TestEnvironment) -> URL:
    """Creates an empty test database for the whole session."""
    url = make_url(test_environment.test_database_url.get_secret_value())
    name = url.database or ""
    if not _TEST_DB_NAME.match(name):
        pytest.fail(f"TEST_DATABASE_URL database name {name!r} must end in _test")
    _recreate_database(url)
    return url


def _recreate_database(url: URL) -> None:
    # CREATE and DROP DATABASE cannot run inside a transaction, hence AUTOCOMMIT,
    # and cannot target the database they are connected to, hence the
    # maintenance database `postgres`.
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote(url.database or "")
            # FORCE disconnects sessions left over from an interrupted earlier run.
            conn.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {quoted}"))
    finally:
        admin.dispose()


@pytest.fixture
def settings(test_environment: _TestEnvironment, test_database_url: URL) -> Settings:
    return Settings(
        database_url=SecretStr(test_database_url.render_as_string(hide_password=False)),
        redis_url=test_environment.redis_url,
    )


@asynccontextmanager
async def _open_client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """In-process HTTP client. Runs the app's lifespan, which ASGITransport does not."""
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        # raise_app_exceptions=False returns the app's own 500 response instead of
        # re-raising inside the test, as a real server would.
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


ClientFactory = Callable[[Settings], AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def client_for() -> ClientFactory:
    """For tests that need an app with modified settings."""
    return _open_client


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with _open_client(settings) as c:
        yield c
