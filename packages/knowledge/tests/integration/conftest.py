"""Fixtures for the knowledge integration tests.

Integration tests (marker `integration`) need the local
Compose Postgres, or the CI service container, and KNOWLEDGE_TEST_DATABASE_URL. That
database is dropped and recreated once per run and migrated with the API's Alembic
chain, because the knowledge tables are part of the API's schema.

No test calls OpenAI: OPENAI_API_KEY is blanked for every test, so code that would
build a real provider from settings finds no key and stops.

The database helpers repeat those in services/api/tests/conftest.py on purpose; see
"Known gaps" in docs/implementation-plan.md. This conftest lives in a package
(`integration`), and unit tests have their own, because mypy treats a conftest.py
outside a package as the top-level module `conftest`, which the API tests already use.
"""

import re
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from northwind_knowledge.db import create_engine as create_async_engine
from northwind_knowledge.db import session_factory
from northwind_knowledge.models import Base

_PYPROJECT = Path(__file__).resolve().parents[4] / "pyproject.toml"
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")


@pytest.fixture(autouse=True)
def _no_openai_key(monkeypatch: pytest.MonkeyPatch) -> None:
    # Environment variables take precedence over .env in pydantic-settings, so a
    # real key in .env is never seen by tests.
    monkeypatch.setenv("OPENAI_API_KEY", "")


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    knowledge_test_database_url: SecretStr


@pytest.fixture(scope="session")
def test_database_url() -> URL:
    try:
        environment = _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        pytest.fail(f"integration tests need KNOWLEDGE_TEST_DATABASE_URL: {exc}")
    url = make_url(environment.knowledge_test_database_url.get_secret_value())
    name = url.database or ""
    if not _TEST_DB_NAME.match(name):
        pytest.fail(f"test database name {name!r} must end in _test")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote(name)
            conn.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {quoted}"))
    finally:
        admin.dispose()
    config = Config(toml_file=_PYPROJECT)
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    return url


@pytest.fixture
def sync_url(test_database_url: URL) -> URL:
    """The test database with every knowledge table emptied first."""
    engine = create_engine(test_database_url)
    tables = ", ".join(table.name for table in Base.metadata.sorted_tables)
    try:
        with engine.begin() as conn:
            conn.execute(text(f"TRUNCATE {tables} CASCADE"))
    finally:
        engine.dispose()
    return test_database_url


@pytest.fixture
async def engine(sync_url: URL) -> AsyncIterator[AsyncEngine]:
    async_engine = create_async_engine(sync_url.render_as_string(hide_password=False))
    yield async_engine
    await async_engine.dispose()


@pytest.fixture
def sessions(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return session_factory(engine)
