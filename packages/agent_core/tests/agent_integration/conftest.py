"""Shared fixtures for the agent_core tests.

Integration tests (marker `integration`) run a real backoffice app in process
(httpx.ASGITransport) on its own test database, AGENT_BACKOFFICE_TEST_DATABASE_URL, and
search a knowledge base ingested with fake embeddings into AGENT_TEST_DATABASE_URL (the
API schema, where the knowledge tables live). Their names differ from the other
members' test databases because every member's session fixture drops and recreates its
own databases in the same pytest run.

The database helpers repeat those in the API and backoffice conftests on purpose
(see the plan's known gaps): test modules cannot import a conftest, and a shared test
package is not worth it yet.

The test directories are packages with names unique in the workspace (`agent_unit`,
`agent_integration`): mypy names modules by their package path, and `conftest`,
`tests`, `unit` and `integration` are already taken by other members.
"""

import asyncio
import re
import secrets
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path

import httpx
import pytest
from alembic import command
from alembic.config import Config
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr, ValidationError
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine, make_url, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_core.backoffice import BackofficeClient
from agent_core.checkpoints import open_pool, setup_checkpoints
from agent_core.context import AgentContext, KnowledgeSearch
from agent_core.knowledge import KnowledgeRetriever
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_backoffice.main import create_app as create_backoffice_app
from northwind_knowledge.chunking import DEFAULT_PROFILE
from northwind_knowledge.documents import load_documents
from northwind_knowledge.embeddings import FAKE_DIMENSIONS, FAKE_MODEL, FakeEmbeddings
from northwind_knowledge.ingest import ingest
from northwind_knowledge.retrieval import RetrievalConfig

_ROOT = Path(__file__).resolve().parents[4]
_BACKOFFICE_PYPROJECT = _ROOT / "services" / "backoffice" / "pyproject.toml"
_PYPROJECT = _ROOT / "pyproject.toml"
KNOWLEDGE_BASE = _ROOT / "knowledge_base"
_TEST_DB_NAME = re.compile(r"^[a-z0-9_]+_test$")
BACKOFFICE_TEST_URL = "http://backoffice.test"


class _TestEnvironment(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", hide_input_in_errors=True)

    agent_backoffice_test_database_url: SecretStr
    agent_test_database_url: SecretStr


@pytest.fixture(scope="session")
def test_environment() -> _TestEnvironment:
    try:
        return _TestEnvironment()
    except ValidationError as exc:
        # Fail rather than skip, so a misconfigured CI job cannot pass silently.
        pytest.fail(
            "integration tests need AGENT_BACKOFFICE_TEST_DATABASE_URL and"
            f" AGENT_TEST_DATABASE_URL: {exc}"
        )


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
async def backoffice_transport(
    backoffice_settings: BackofficeSettings,
) -> AsyncIterator[httpx.AsyncBaseTransport]:
    """Transport to a real backoffice app in this process, with its lifespan running."""
    app = create_backoffice_app(backoffice_settings)
    async with app.router.lifespan_context(app):
        yield httpx.ASGITransport(app=app, raise_app_exceptions=False)


@pytest.fixture
async def backoffice_http(
    backoffice_transport: httpx.AsyncBaseTransport,
) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client whose requests reach the in-process backoffice."""
    async with httpx.AsyncClient(
        transport=backoffice_transport, base_url=BACKOFFICE_TEST_URL
    ) as http:
        yield http


Sandbox = Callable[[str], Awaitable[uuid.UUID]]


@pytest.fixture
def sandbox(backoffice_http: httpx.AsyncClient, backoffice_settings: BackofficeSettings) -> Sandbox:
    """Provisions a sandbox account for a scenario, as the API does for a demo session."""

    async def provision(scenario: str) -> uuid.UUID:
        token = backoffice_settings.provisioner_token.get_secret_value()
        response = await backoffice_http.post(
            "/v1/admin/sandboxes",
            json={"scenario": scenario},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 201, response.text
        return uuid.UUID(response.json()["account_id"])

    return provision


@pytest.fixture
def backoffice_client(
    backoffice_http: httpx.AsyncClient, backoffice_settings: BackofficeSettings
) -> BackofficeClient:
    return BackofficeClient(backoffice_http, backoffice_settings.agent_token)


@pytest.fixture(scope="session")
def knowledge_database_url(test_environment: _TestEnvironment) -> str:
    """The API schema with the knowledge base ingested using fake embeddings, once per
    session. Fake embeddings only reflect shared words, which is enough to test the
    plumbing; retrieval quality was measured in M4 with real embeddings."""
    url = make_url(test_environment.agent_test_database_url.get_secret_value())
    _recreate_database(url)
    config = Config(toml_file=_PYPROJECT)
    rendered = url.render_as_string(hide_password=False)
    config.attributes["database_url"] = rendered
    command.upgrade(config, "head")

    async def load() -> None:
        engine = create_async_engine(rendered)
        try:
            await ingest(
                async_sessionmaker(engine, expire_on_commit=False),
                load_documents(KNOWLEDGE_BASE),
                DEFAULT_PROFILE,
                FAKE_MODEL,
                FAKE_DIMENSIONS,
                FakeEmbeddings(FAKE_DIMENSIONS),
            )
        finally:
            await engine.dispose()

    asyncio.run(load())
    return rendered


@pytest.fixture
async def knowledge(knowledge_database_url: str) -> AsyncIterator[KnowledgeRetriever]:
    engine = create_async_engine(knowledge_database_url)
    try:
        yield KnowledgeRetriever(
            async_sessionmaker(engine, expire_on_commit=False),
            FakeEmbeddings(FAKE_DIMENSIONS),
            RetrievalConfig(model=FAKE_MODEL, dimensions=FAKE_DIMENSIONS),
        )
    finally:
        await engine.dispose()


class RecordingHandoffs:
    """Test double for the API's handoff table: same (thread, call), same reference."""

    def __init__(self) -> None:
        self.cases: dict[tuple[uuid.UUID, str], tuple[str, str, str]] = {}

    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str:
        key = (thread_id, tool_call_id)
        if key not in self.cases:
            self.cases[key] = (f"CASE-{len(self.cases) + 1:04d}", reason, summary)
        return self.cases[key][0]


ContextFactory = Callable[..., AgentContext]


@pytest.fixture
def context_for(
    backoffice_client: BackofficeClient, knowledge: KnowledgeRetriever
) -> ContextFactory:
    """An AgentContext for one sandbox account, as the API builds it from a session."""

    def build(
        account_id: uuid.UUID,
        *,
        backoffice: BackofficeClient | None = None,
        knowledge_search: KnowledgeSearch | None = None,
    ) -> AgentContext:
        return AgentContext(
            thread_id=uuid.uuid4(),
            account_id=account_id,
            backoffice=backoffice or backoffice_client,
            knowledge=knowledge_search or knowledge,
            handoffs=RecordingHandoffs(),
        )

    return build


@pytest.fixture(scope="session")
def checkpoint_database_url(knowledge_database_url: str) -> str:
    """The same database with the checkpoint schema set up, as the deployment step
    `setup-checkpoints` does. Run twice to show it is safe to repeat."""
    asyncio.run(setup_checkpoints(knowledge_database_url))
    asyncio.run(setup_checkpoints(knowledge_database_url))
    return knowledge_database_url


CheckpointerFactory = Callable[[], AbstractAsyncContextManager[AsyncPostgresSaver]]


@pytest.fixture
def postgres_checkpointer(checkpoint_database_url: str) -> CheckpointerFactory:
    """Opens a fresh pool and checkpointer, as a newly started process would."""

    @asynccontextmanager
    async def open_checkpointer() -> AsyncIterator[AsyncPostgresSaver]:
        pool = open_pool(checkpoint_database_url, max_size=2)
        await pool.open()
        try:
            # The pool is typed for tuple rows; dict_row is set in its connection kwargs.
            yield AsyncPostgresSaver(pool)  # type: ignore[arg-type]
        finally:
            await pool.close()

    return open_checkpointer
