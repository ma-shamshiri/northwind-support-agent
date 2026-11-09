"""Shared fixtures for the backoffice tests.

Integration tests (marker `integration`) need the local Compose Postgres and Redis, or
the CI service containers, and read BACKOFFICE_TEST_DATABASE_URL and
BACKOFFICE_TEST_REDIS_URL from the environment or `.env`. Service tokens are
generated fresh for every test session, so no token value exists in any file, here or
in CI.

The database helpers repeat the API's (services/api/tests/conftest.py) on purpose;
see the note on duplication in northwind_backoffice.errors.

This directory has an `__init__.py` so mypy names this module `tests.conftest`; the
API's conftest is the top-level `conftest`, and two modules of the same name clash.
"""

import re
import secrets
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from redis.asyncio import Redis
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.engine import URL

from northwind_backoffice.config import Settings
from northwind_backoffice.main import create_app
from northwind_backoffice.models import Base, Plan

_PYPROJECT = Path(__file__).resolve().parents[1] / "pyproject.toml"

# The fixture drops and recreates this database, so it refuses any name that does
# not look like a disposable test database.
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    backoffice_test_database_url: SecretStr
    # Fault-injection tests only. A Redis database of its own, so test runs never
    # touch the fault rules of a locally running backoffice.
    backoffice_test_redis_url: SecretStr | None = None


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        pytest.fail(f"backoffice integration tests need BACKOFFICE_TEST_DATABASE_URL: {exc}")


@pytest.fixture(scope="session")
def test_database_url(test_environment: _TestEnvironment) -> URL:
    """Creates the test database once per session and migrates it to the latest schema."""
    url = make_url(test_environment.backoffice_test_database_url.get_secret_value())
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
    # CREATE and DROP DATABASE cannot run inside a transaction (hence AUTOCOMMIT) or
    # target the database they are connected to (hence the maintenance database).
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            name = conn.dialect.identifier_preparer.quote(url.database or "")
            for statement in statements:
                conn.execute(text(statement.format(name=name)))
    finally:
        admin.dispose()


def make_settings(database_url: str, **overrides: object) -> Settings:
    """Settings with freshly generated tokens, for unit and integration tests."""
    values: dict[str, object] = {
        "database_url": SecretStr(database_url),
        "agent_token": SecretStr(secrets.token_urlsafe(32)),
        "admin_token": SecretStr(secrets.token_urlsafe(32)),
        "provisioner_token": SecretStr(secrets.token_urlsafe(32)),
    }
    values.update(overrides)
    return Settings.model_validate(values)


MigrateFn = Callable[[URL, str], None]


@pytest.fixture
def run_migration() -> MigrateFn:
    return migrate


@pytest.fixture
def empty_database_url(test_environment: _TestEnvironment) -> Iterator[URL]:
    """A second, empty database next to the test database, dropped afterwards, for
    tests that migrate up and down or create databases."""
    base = make_url(test_environment.backoffice_test_database_url.get_secret_value())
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
    """Empties every table except the plan catalogue before a test.

    The catalogue is reference data seeded by the migration, so it stays, as it does
    in a data reset. Truncation (not a rolled-back transaction) lets concurrency tests
    commit on several connections; running before each test leaves a failed test's
    data in place for inspection.
    """
    tables = ", ".join(
        table.name for table in Base.metadata.sorted_tables if table is not Plan.__table__
    )
    with db_engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} CASCADE"))


# Nothing listens on port 1, so a connection is refused at once. Unit tests that
# never touch the database use this URL; creating the engine does not connect.
UNREACHABLE_DATABASE_URL = "postgresql+psycopg://nobody@127.0.0.1:1/nothing_test"


@pytest.fixture
def offline_settings() -> Settings:
    return make_settings(UNREACHABLE_DATABASE_URL)


@pytest.fixture
def settings(test_database_url: URL, clean_database: None) -> Settings:
    return make_settings(test_database_url.render_as_string(hide_password=False))


@asynccontextmanager
async def open_client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """In-process HTTP client. Runs the app's lifespan, which ASGITransport does not."""
    async with app.router.lifespan_context(app):
        # raise_app_exceptions=False returns the app's own 500 response instead of
        # re-raising inside the test, as a real server would.
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def client_for() -> ClientFactory:
    """For tests that build their own app (modified settings or extra routes)."""
    return open_client


@pytest.fixture
async def fault_settings(
    settings: Settings, test_environment: _TestEnvironment
) -> AsyncIterator[Settings]:
    """Settings with fault injection on, against a Redis emptied of fault keys."""
    redis_url = test_environment.backoffice_test_redis_url
    if redis_url is None:
        pytest.fail("fault-injection tests need BACKOFFICE_TEST_REDIS_URL")
    await _delete_fault_keys(redis_url)
    yield settings.model_copy(
        update={
            "fault_injection_enabled": True,
            "redis_url": redis_url,
            "fault_max_hang_seconds": 0.3,
        }
    )
    await _delete_fault_keys(redis_url)


async def _delete_fault_keys(redis_url: SecretStr) -> None:
    # Only this service's keys, never FLUSHDB: the database may be shared.
    redis = Redis.from_url(redis_url.get_secret_value())
    try:
        keys = [key async for key in redis.scan_iter(match="backoffice:faults:*")]
        if keys:
            await redis.delete(*keys)
    finally:
        await redis.aclose()


@pytest.fixture
def agent_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.agent_token.get_secret_value()}"}


@pytest.fixture
def admin_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.admin_token.get_secret_value()}"}


@pytest.fixture
def provisioner_headers(settings: Settings) -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.provisioner_token.get_secret_value()}"}


@pytest.fixture
async def client(settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    async with open_client(create_app(settings)) as c:
        yield c
