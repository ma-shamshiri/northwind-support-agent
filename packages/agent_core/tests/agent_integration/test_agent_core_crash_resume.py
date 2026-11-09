"""Crash and resume: an action interrupted while it executes happens exactly once.

A confirmed request runs through the action graph with the Postgres checkpointer. The
process then "dies" while `execute` is sending the credit: either after the backoffice
committed it, or before the request left. A new checkpointer on a new pool (a
restarted process) advances the same request again. The backoffice must receive the
same Idempotency-Key both times and hold exactly one credit.

The key comes from the action request's ID (agent_core.actions.action_key), not from
anything in the checkpoint, so it is the same however much of the run was saved.

Two ways to die. An exception is fast and runs in this process. The process-kill test
runs the first half in a child process that ends with os._exit in the middle of the
request: only checkpoints committed before that survive.
"""

import asyncio
import json
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from agent_core import actions
from agent_core.actions import ActionRunner
from agent_core.backoffice import BackofficeClient
from agent_core.checkpoints import SCHEMA, conninfo
from agent_core.context import AgentContext

pytestmark = pytest.mark.integration

Sandbox = Callable[[str], Awaitable[uuid.UUID]]
ContextFactory = Callable[..., AgentContext]
CheckpointerFactory = Callable[[], AbstractAsyncContextManager[AsyncPostgresSaver]]


class SimulatedCrash(Exception):  # noqa: N818 - it stands for the process dying
    """Raised from inside the tools node, where a real crash would stop the process."""


class CrashOnce(httpx.AsyncBaseTransport):
    """Lets every request through, except that the first credit request "crashes" the
    process, either after the backoffice handled it or before it was sent."""

    def __init__(self, inner: httpx.AsyncBaseTransport, *, after_commit: bool) -> None:
        self.inner = inner
        self.after_commit = after_commit
        self.armed = True
        self.keys: list[str] = []
        self.replayed: list[bool] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        is_credit = request.method == "POST" and request.url.path.endswith("/credits")
        if not is_credit:
            return await self.inner.handle_async_request(request)
        self.keys.append(request.headers["Idempotency-Key"])
        if self.armed:
            self.armed = False
            if self.after_commit:
                response = await self.inner.handle_async_request(request)
                await response.aread()
                assert response.status_code == 201
            raise SimulatedCrash
        response = await self.inner.handle_async_request(request)
        self.replayed.append(response.headers.get("Idempotent-Replayed") == "true")
        return response


async def _credit_arguments(backoffice: BackofficeClient, account: uuid.UUID) -> dict[str, Any]:
    invoice = (await backoffice.invoices(account))[0]
    return {
        "invoice_id": str(invoice.id),
        "amount_cents": 500,
        "reason_code": "service_issue",
        "amount_basis": "customer_request",
    }


@pytest.fixture
async def crash_client(
    backoffice_transport: httpx.AsyncBaseTransport, backoffice_settings: Any
) -> AsyncIterator[Callable[[bool], tuple[BackofficeClient, CrashOnce]]]:
    clients: list[httpx.AsyncClient] = []

    def build(after_commit: bool) -> tuple[BackofficeClient, CrashOnce]:
        transport = CrashOnce(backoffice_transport, after_commit=after_commit)
        http = httpx.AsyncClient(transport=transport, base_url="http://backoffice.test")
        clients.append(http)
        return BackofficeClient(http, backoffice_settings.agent_token), transport

    yield build
    for http in clients:
        await http.aclose()


@pytest.mark.parametrize("after_commit", [True, False], ids=["after-commit", "before-send"])
async def test_resumed_action_happens_exactly_once(
    sandbox: Sandbox,
    context_for: ContextFactory,
    postgres_checkpointer: CheckpointerFactory,
    backoffice_client: BackofficeClient,
    crash_client: Callable[[bool], tuple[BackofficeClient, CrashOnce]],
    after_commit: bool,
) -> None:
    account = await sandbox("billing_question")
    client, transport = crash_client(after_commit)
    ctx = context_for(account, backoffice=client)
    request_id = uuid.uuid4()
    arguments = await _credit_arguments(backoffice_client, account)

    async with postgres_checkpointer() as checkpointer:
        with pytest.raises(SimulatedCrash):
            await ActionRunner(checkpointer).advance(
                ctx, request_id, "issue_credit", arguments, "confirmed"
            )

    # A restarted process: new pool, new checkpointer, same request.
    async with postgres_checkpointer() as checkpointer:
        progress = await ActionRunner(checkpointer).advance(
            ctx, request_id, "issue_credit", arguments, "confirmed"
        )

    assert progress.stage == "executed"
    expected = actions.action_key(request_id)
    assert transport.keys == [expected, expected]
    # After a commit the backoffice replays; before the send it executes for the first time.


async def test_checkpoints_live_in_their_own_schema(
    checkpoint_database_url: str, postgres_checkpointer: CheckpointerFactory
) -> None:
    async with postgres_checkpointer():
        pass
    async with await psycopg.AsyncConnection.connect(conninfo(checkpoint_database_url)) as conn:
        rows = await (
            await conn.execute(
                "SELECT table_schema, table_name FROM information_schema.tables"
                " WHERE table_name LIKE 'checkpoint%' ORDER BY table_name"
            )
        ).fetchall()
    assert {schema for schema, _ in rows} == {SCHEMA}
    assert {name for _, name in rows} == {
        "checkpoint_blobs",
        "checkpoint_migrations",
        "checkpoint_writes",
        "checkpoints",
    }


_CHILD = Path(__file__).with_name("crash_process.py")


@pytest.mark.parametrize("after_commit", [True, False], ids=["after-commit", "before-send"])
async def test_write_survives_a_killed_process(
    sandbox: Sandbox,
    checkpoint_database_url: str,
    postgres_checkpointer: CheckpointerFactory,
    backoffice_settings: Any,
    backoffice_client: BackofficeClient,
    context_for: ContextFactory,
    backoffice_transport: httpx.AsyncBaseTransport,
    after_commit: bool,
) -> None:
    account = await sandbox("billing_question")
    request_id = uuid.uuid4()
    arguments = await _credit_arguments(backoffice_client, account)
    child = await asyncio.create_subprocess_exec(
        sys.executable,
        str(_CHILD),
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    arguments = {
        "backoffice_database_url": backoffice_settings.database_url.get_secret_value(),
        "agent_token": backoffice_settings.agent_token.get_secret_value(),
        "admin_token": backoffice_settings.admin_token.get_secret_value(),
        "provisioner_token": backoffice_settings.provisioner_token.get_secret_value(),
        "checkpoint_database_url": checkpoint_database_url,
        "request_id": str(request_id),
        "account_id": str(account),
        "arguments": arguments,
        "after_commit": after_commit,
    }
    stdout, stderr = await asyncio.wait_for(
        child.communicate(json.dumps(arguments).encode()), timeout=60
    )
    assert child.returncode == 17, stderr.decode()[-2000:]
    sent_key = stdout.decode().strip()
    committed = [c.amount_cents for c in await backoffice_client.credits(account)]
    assert committed == ([500] if after_commit else [])

    recorder = CrashOnce(backoffice_transport, after_commit=False)
    recorder.armed = False
    http = httpx.AsyncClient(transport=recorder, base_url="http://backoffice.test")
    ctx = context_for(account, backoffice=BackofficeClient(http, backoffice_settings.agent_token))
    try:
        async with postgres_checkpointer() as checkpointer:
            progress = await ActionRunner(checkpointer).advance(
                ctx, request_id, "issue_credit", arguments, "confirmed"
            )
    finally:
        await http.aclose()
    assert progress.stage == "executed"
    assert sent_key == actions.action_key(request_id)
    assert recorder.keys == [sent_key]
    assert recorder.replayed == [after_commit]
    assert [c.amount_cents for c in await backoffice_client.credits(account)] == [500]
