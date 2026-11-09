"""Shared fixtures for the agent_core tests.

Unit tests use none of the database fixtures. Integration tests (marker `integration`)
run a real backoffice app in process (httpx.ASGITransport) on its own test database,
AGENT_BACKOFFICE_TEST_DATABASE_URL. Its name differs from the backoffice's and the
API's test databases because every member's session fixture drops and recreates its
own database in the same pytest run.

The database helpers repeat those in the API and backoffice conftests on purpose
(see the plan's known gaps): test modules cannot import a conftest, and a shared test
package is not worth it yet.

The test directories are packages with names unique in the workspace (`agent_unit`,
`agent_integration`): mypy names modules by their package path, and `conftest`,
`tests`, `unit` and `integration` are already taken by other members.
"""

import re
import secrets
from collections.abc import AsyncIterator
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import URL

from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_backoffice.main import create_app as create_backoffice_app

_BACKOFFICE_PYPROJECT = (
    Path(__file__).resolve().parents[4] / "services" / "backoffice" / "pyproject.toml"
)
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")
BACKOFFICE_TEST_URL = "http://backoffice.test"


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    agent_backoffice_test_database_url: SecretStr


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        pytest.fail(f"integration tests need AGENT_BACKOFFICE_TEST_DATABASE_URL: {exc}")


def _recreate_database(url: URL) -> None:
    name = url.database or ""
    if not _TEST_DB_NAME.match(name):
        pytest.fail(f"test database name {name!r} must end in _test")
    # AUTOCOMMIT and the maintenance database: CREATE and DROP DATABASE cannot run in
    # a transaction or target the database they are connected to.
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            quoted = conn.dialect.identifier_preparer.quote(name)
            conn.execute(text(f"DROP DATABASE IF EXISTS {quoted} WITH (FORCE)"))
            conn.execute(text(f"CREATE DATABASE {quoted}"))
    finally:
        admin.dispose()


@pytest.fixture(scope="session")
def backoffice_settings(test_environment: _TestEnvironment) -> BackofficeSettings:
    """A migrated backoffice database (once per session) and settings with fresh
    tokens. Sandboxes are not cleaned between tests: each test provisions its own."""
    url = make_url(test_environment.agent_backoffice_test_database_url.get_secret_value())
    _recreate_database(url)
    config = Config(toml_file=_BACKOFFICE_PYPROJECT)
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    command.upgrade(config, "head")
    # _env_file=None: optional switches in a developer's .env (fault injection, reset)
    # must not change what these tests run against.
    return BackofficeSettings(
        _env_file=None,
        database_url=SecretStr(url.render_as_string(hide_password=False)),
        agent_token=SecretStr(secrets.token_urlsafe(32)),
        admin_token=SecretStr(secrets.token_urlsafe(32)),
        provisioner_token=SecretStr(secrets.token_urlsafe(32)),
    )


@pytest.fixture
async def backoffice_http(
    backoffice_settings: BackofficeSettings,
) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client whose requests reach a real backoffice app in this process."""
    app = create_backoffice_app(backoffice_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url=BACKOFFICE_TEST_URL) as http:
            yield http
