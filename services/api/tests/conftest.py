"""Shared fixtures for the api tests.

Unit tests use none of the database fixtures. Integration tests (marker
`integration`) need the local Compose Postgres and Redis, or the CI service
containers, and read TEST_DATABASE_URL, REDIS_URL and API_BACKOFFICE_TEST_DATABASE_URL
from the environment or `.env`.

Every app under test talks to a real backoffice app running in process (through
httpx.ASGITransport) on its own test database, so demo sessions get real sandboxes.
The backoffice database has its own name because the backoffice's own tests drop and
recreate theirs in the same pytest run.

The agent never calls a real model or embeds with OpenAI here: every app gets a
scripted chat model (agent_core.testing) and a stub knowledge search. A test that
needs particular replies puts steps in the `chat_model` fixture's script.

Only one conftest.py exists per member: mypy treats test files as top-level modules,
so a second conftest.py would clash with this one.
"""

import asyncio
import json
import re
import secrets
import uuid
from collections.abc import AsyncIterator, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from datetime import timedelta
from pathlib import Path
from typing import Protocol

import httpx
import pytest
from alembic import command
from alembic.config import Config
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Engine, create_engine, make_url, text
from sqlalchemy.engine import URL

from agent_core.checkpoints import setup_checkpoints
from agent_core.context import KnowledgeHit, KnowledgeResult
from agent_core.testing import ScriptedChatModel, respond
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.models import Base
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_backoffice.main import create_app as create_backoffice_app

_PYPROJECT = Path(__file__).resolve().parents[3] / "pyproject.toml"
_BACKOFFICE_PYPROJECT = Path(__file__).resolve().parents[2] / "backoffice" / "pyproject.toml"
# Requests to this base URL go to the in-process backoffice, never over the network.
BACKOFFICE_TEST_URL = "http://backoffice.test"

# The fixture drops and recreates this database, so it refuses any name that does
# not look like a disposable test database.
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    test_database_url: SecretStr
    redis_url: SecretStr
    api_backoffice_test_database_url: SecretStr
    # Fault rules of the in-process backoffice, for the fault-injection tests: the
    # backoffice tests' Redis database (2); both delete only backoffice:faults:* keys.
    backoffice_test_redis_url: SecretStr | None = None


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        # Run `uv run pytest -m "not integration"` for unit tests only.
        pytest.fail(
            "integration tests need TEST_DATABASE_URL, REDIS_URL and"
            f" API_BACKOFFICE_TEST_DATABASE_URL: {exc}"
        )


@pytest.fixture(scope="session")
def test_database_url(test_environment: _TestEnvironment) -> URL:
    """Creates the test database once per session and migrates it to the latest schema.

    Running the real migrations (instead of `metadata.create_all`) means the tests
    exercise exactly the schema that deployments get.
    """
    url = make_url(test_environment.test_database_url.get_secret_value())
    recreate_database(url)
    migrate(url, "head")
    # The agent's checkpoint tables, as the setup-checkpoints deployment step does.
    asyncio.run(setup_checkpoints(url.render_as_string(hide_password=False)))
    return url


def alembic_config(url: URL, toml_file: Path = _PYPROJECT) -> Config:
    config = Config(toml_file=toml_file)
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


@pytest.fixture(scope="session")
def backoffice_database_url(test_environment: _TestEnvironment) -> URL:
    """The in-process backoffice's database, created and migrated once per session.
    Sandboxes are never cleaned between tests: each test provisions its own."""
    url = make_url(test_environment.api_backoffice_test_database_url.get_secret_value())
    recreate_database(url)
    command.upgrade(alembic_config(url, _BACKOFFICE_PYPROJECT), "head")
    return url


@pytest.fixture(scope="session")
def backoffice_settings(backoffice_database_url: URL) -> BackofficeSettings:
    # _env_file=None: optional backoffice switches in a developer's .env (fault
    # injection, reset) must not change what these tests run against.
    return BackofficeSettings(
        _env_file=None,
        database_url=SecretStr(backoffice_database_url.render_as_string(hide_password=False)),
        agent_token=SecretStr(secrets.token_urlsafe(32)),
        admin_token=SecretStr(secrets.token_urlsafe(32)),
        provisioner_token=SecretStr(secrets.token_urlsafe(32)),
    )


@pytest.fixture
async def backoffice_transport(
    backoffice_settings: BackofficeSettings,
) -> AsyncIterator[httpx.AsyncBaseTransport]:
    """Transport to a real backoffice app in this process, with its lifespan running."""
    app = create_backoffice_app(backoffice_settings)
    async with app.router.lifespan_context(app):
        yield httpx.ASGITransport(app=app, raise_app_exceptions=False)


class Faults:
    """Fault rules of an in-process backoffice with fault injection on (ADR 0002)."""

    def __init__(self, transport: httpx.AsyncBaseTransport, admin_token: str) -> None:
        self.transport = transport
        self._admin = {"Authorization": f"Bearer {admin_token}"}

    async def set(self, name: str, **rule: object) -> None:
        async with httpx.AsyncClient(transport=self.transport, base_url="http://bo") as bo:
            response = await bo.put(f"/v1/admin/faults/{name}", json=rule, headers=self._admin)
            assert response.status_code in (200, 201), response.text

    async def clear(self) -> None:
        async with httpx.AsyncClient(transport=self.transport, base_url="http://bo") as bo:
            response = await bo.delete("/v1/admin/faults", headers=self._admin)
            assert response.status_code == 204, response.text

    async def fired(self, name: str) -> int:
        async with httpx.AsyncClient(transport=self.transport, base_url="http://bo") as bo:
            rules = (await bo.get("/v1/admin/faults", headers=self._admin)).json()
        return next(int(rule["fired"]) for rule in rules if rule["name"] == name)


@pytest.fixture
async def faults(
    backoffice_settings: BackofficeSettings, test_environment: _TestEnvironment
) -> AsyncIterator[Faults]:
    """An in-process backoffice whose requests fail as the test's rules say. Pass
    `faults.transport` to `client_for`. Hangs are capped at 3 seconds."""
    if test_environment.backoffice_test_redis_url is None:
        pytest.fail("fault-injection tests need BACKOFFICE_TEST_REDIS_URL")
    settings = backoffice_settings.model_copy(
        update={
            "fault_injection_enabled": True,
            "redis_url": test_environment.backoffice_test_redis_url,
            "fault_max_hang_seconds": 3.0,
        }
    )
    app = create_backoffice_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        injected = Faults(transport, settings.admin_token.get_secret_value())
        await injected.clear()
        try:
            yield injected
        finally:
            await injected.clear()


@pytest.fixture
def settings(
    test_environment: _TestEnvironment,
    test_database_url: URL,
    clean_database: None,
    backoffice_settings: BackofficeSettings,
) -> Settings:
    # _env_file=None: optional switches in a developer's .env (scripted demo mode,
    # model settings) must not change what these tests run against; CI has no .env.
    return Settings(
        _env_file=None,
        database_url=SecretStr(test_database_url.render_as_string(hide_password=False)),
        redis_url=test_environment.redis_url,
        backoffice_url=BACKOFFICE_TEST_URL,
        backoffice_provisioner_token=backoffice_settings.provisioner_token,
        backoffice_agent_token=backoffice_settings.agent_token,
        openai_api_key=None,
        # Tests open many demo sessions from one address; the limit tests enable them.
        # Their own key prefix per test keeps counters (spending too) apart.
        rate_limits_enabled=False,
        limits_key_prefix=f"test-limits-{uuid.uuid4().hex}",
    )


def _any_reply(messages: object) -> object:
    # A fresh tool-call ID per reply, as a real model gives.
    return respond("Thanks, I have noted that.", call_id=f"call_{uuid.uuid4().hex[:12]}")


@pytest.fixture
def chat_model() -> ScriptedChatModel:
    """The scripted model every test app uses. Steps added to `steps` run first; after
    that, every turn gets a plain answer."""
    return ScriptedChatModel(steps=[], default=_any_reply)


class StubKnowledge:
    """Knowledge search without embeddings: returns `hits` for every query."""

    def __init__(self) -> None:
        self.hits: list[KnowledgeHit] = []

    async def search(self, query: str) -> KnowledgeResult:
        return KnowledgeResult(hits=list(self.hits), embedding_tokens=len(query.split()))


@pytest.fixture
def knowledge() -> StubKnowledge:
    return StubKnowledge()


class FakeRooms:
    """The LiveKit server for tests: records dispatches, signs nothing real."""

    url = "ws://livekit.test"

    def __init__(self) -> None:
        self.dispatches: list[tuple[str, dict[str, str]]] = []
        self.fail = False

    async def dispatch(self, room: str, metadata: str) -> None:
        if self.fail:
            raise ConnectionError("LiveKit unreachable")
        self.dispatches.append((room, json.loads(metadata)))

    def join_token(self, room: str, identity: str, ttl: timedelta) -> str:
        return f"join:{room}:{identity}"


@pytest.fixture
def voice_rooms() -> FakeRooms:
    return FakeRooms()


@asynccontextmanager
async def open_client(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    chat_model: ScriptedChatModel,
    knowledge: StubKnowledge,
    voice_rooms: FakeRooms | None = None,
) -> AsyncIterator[httpx.AsyncClient]:
    """In-process HTTP client. Runs the app's lifespan, which ASGITransport does not."""
    app = create_app(
        settings,
        backoffice_transport=backoffice_transport,
        chat_model=chat_model,
        knowledge=knowledge,
        voice_rooms=voice_rooms,
    )
    async with app.router.lifespan_context(app):
        # raise_app_exceptions=False returns the app's own 500 response instead of
        # re-raising inside the test, as a real server would.
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


class ClientFactory(Protocol):
    def __call__(
        self, settings: Settings, backoffice_transport: httpx.AsyncBaseTransport | None = None
    ) -> AbstractAsyncContextManager[httpx.AsyncClient]: ...


@pytest.fixture
def client_for(
    backoffice_transport: httpx.AsyncBaseTransport,
    chat_model: ScriptedChatModel,
    knowledge: StubKnowledge,
) -> ClientFactory:
    """For tests that need an app with modified settings, or another backoffice
    transport (for example one that fails); by default the in-process backoffice."""

    in_process = backoffice_transport

    def factory(
        settings: Settings, backoffice_transport: httpx.AsyncBaseTransport | None = None
    ) -> AbstractAsyncContextManager[httpx.AsyncClient]:
        return open_client(settings, backoffice_transport or in_process, chat_model, knowledge)

    return factory


@pytest.fixture
async def client(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    chat_model: ScriptedChatModel,
    knowledge: StubKnowledge,
    voice_rooms: FakeRooms,
) -> AsyncIterator[httpx.AsyncClient]:
    async with open_client(settings, backoffice_transport, chat_model, knowledge, voice_rooms) as c:
        yield c
