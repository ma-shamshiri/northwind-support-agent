"""Shared fixtures for the api tests.

Unit tests use none of the database fixtures. Integration tests (marker
`integration`) need the local Compose Postgres and Redis, or the CI service
containers, and read TEST_DATABASE_URL and REDIS_URL from the environment or `.env`.

Only one conftest.py exists per member: mypy treats test files as top-level modules,
so a second conftest.py would clash with this one.
"""

import re
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.engine import URL

from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.models import Base

_PYPROJECT = Path(__file__).resolve().parents[3] / "pyproject.toml"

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
    """Creates the test database once per session and migrates it to the latest schema.

    Running the real migrations (instead of `metadata.create_all`) means the tests
    exercise exactly the schema that deployments get.
    """
    url = make_url(test_environment.test_database_url.get_secret_value())
    recreate_database(url)
    migrate(url, "head")
    return url


def alembic_config(url: URL) -> Config:
    config = Config(toml_file=_PYPROJECT)
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    return config


def migrate(url: URL, revision: str) -> None:
    """Upgrades (or, for `base`, downgrades) the database at `url` to `revision`."""
    if revision == "base":
        command.downgrade(alembic_config(url), "base")
    else:
        command.upgrade(alembic_config(url), revision)


def recreate_database(url: URL) -> None:
    """Drops and creates an empty database. Refuses names not ending in _test."""
    name = url.database or ""
    if not _TEST_DB_NAME.match(name):
        pytest.fail(f"test database name {name!r} must end in _test")
    _admin_execute(url, "DROP DATABASE IF EXISTS {name} WITH (FORCE)", "CREATE DATABASE {name}")


def drop_database(url: URL) -> None:
    _admin_execute(url, "DROP DATABASE IF EXISTS {name} WITH (FORCE)")


def _admin_execute(url: URL, *statements: str) -> None:
    # CREATE and DROP DATABASE cannot run inside a transaction, hence AUTOCOMMIT,
    # and cannot target the database they are connected to, hence the maintenance
    # database `postgres`. FORCE disconnects sessions left over from an
    # interrupted earlier run.
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            name = conn.dialect.identifier_preparer.quote(url.database or "")
            for statement in statements:
                conn.execute(text(statement.format(name=name)))
    finally:
        admin.dispose()


MigrateFn = Callable[[URL, str], None]


@pytest.fixture
def run_migration() -> MigrateFn:
    return migrate


@pytest.fixture
def empty_database_url(test_environment: _TestEnvironment) -> Iterator[URL]:
    """A second, empty database next to the test database, dropped afterwards.

    For tests that migrate up and down, so they never disturb the shared test schema
    and do not depend on test order.
    """
    base = make_url(test_environment.test_database_url.get_secret_value())
    url = base.set(database=(base.database or "").removesuffix("_test") + "_scratch_test")
    recreate_database(url)
    yield url
    drop_database(url)


@pytest.fixture(scope="session")
def db_engine(test_database_url: URL) -> Iterator[Engine]:
    """Synchronous engine on the test database, for setup and direct assertions."""
    engine = create_engine(test_database_url)
    yield engine
    engine.dispose()


@pytest.fixture
def clean_database(db_engine: Engine) -> None:
    """Empties every table before a test.

    Truncation rather than a rolled-back transaction per test: concurrency tests need
    several real connections that commit, which a wrapping transaction would hide.
    It runs before (not after) each test, so a failed test leaves its data in place
    for inspection, and the next test still starts clean.
    """
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


@pytest.fixture
def settings(
    test_environment: _TestEnvironment, test_database_url: URL, clean_database: None
) -> Settings:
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
