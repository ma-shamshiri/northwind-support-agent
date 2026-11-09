"""Crash and resume: a write interrupted mid-turn happens exactly once.

The graph runs with the Postgres checkpointer until the model asks for a credit and
the gate has assigned its key (checkpointed with durability "sync"). The process then
"dies" while the tools node is sending the credit: either after the backoffice
committed it, or before the request left. A new checkpointer on a new pool (a
restarted process) resumes the thread. The backoffice must receive the same
Idempotency-Key both times and hold exactly one credit.

Two ways to die. An exception is fast and runs in this process, but LangGraph saves
its state on any exit, including an error, so it cannot tell durability modes apart.
The process-kill test runs the first half in a child process that ends with os._exit
in the middle of the request: only checkpoints committed before that survive, which
is what durability "sync" guarantees.
"""

import asyncio
import json
import sys
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
import psycopg
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver

from agent_core import gate
from agent_core.backoffice import BackofficeClient
from agent_core.checkpoints import SCHEMA, conninfo
from agent_core.context import AgentContext
from agent_core.graph import Agent
from agent_core.testing import ScriptedChatModel, call, respond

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


def _credit_from_invoices(messages: list[BaseMessage]) -> AIMessage:
    import json

    result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
    invoice = json.loads(result.text.split("\n")[1])[0]["id"]
    return call(
        "issue_credit", "credit", invoice_id=invoice, amount_cents=500, reason_code="service_issue"
    )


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
async def test_resumed_write_happens_exactly_once(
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

    first_model = ScriptedChatModel(steps=[call("list_invoices", "inv"), _credit_from_invoices])
    async with postgres_checkpointer() as checkpointer:
        agent = Agent(first_model, model_name="scripted", checkpointer=checkpointer)
        with pytest.raises(SimulatedCrash):
            await agent.run(ctx, "Please credit $5 for yesterday")

    # A restarted process: new pool, new checkpointer, new model. The model is not
    # asked again before the interrupted tool call finishes.
    second_model = ScriptedChatModel(steps=[respond("The $5 credit is applied.", "action_result")])
    async with postgres_checkpointer() as checkpointer:
        agent = Agent(second_model, model_name="scripted", checkpointer=checkpointer)
        assert await agent.unfinished(ctx)
        outcome = await agent.resume(ctx)
        assert not await agent.unfinished(ctx)

    assert outcome.reply is not None
    assert outcome.reply["kind"] == "action_result"
    assert len(second_model.calls) == 1
    # Same key both times, derived from the thread and the model's tool-call ID.
    expected = gate.idempotency_key(ctx.thread_id, "credit")
    assert transport.keys == [expected, expected]
    # After a commit the backoffice replays; before the send it executes for the first time.
    assert transport.replayed == [after_commit]
    assert [c.amount_cents for c in await backoffice_client.credits(account)] == [500]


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
    thread_id = uuid.uuid4()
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
        "thread_id": str(thread_id),
        "account_id": str(account),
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
    # The same thread the child was working on.
    ctx = replace(
        context_for(account, backoffice=BackofficeClient(http, backoffice_settings.agent_token)),
        thread_id=thread_id,
    )
    model = ScriptedChatModel(steps=[respond("The $5 credit is applied.", "action_result")])
    try:
        async with postgres_checkpointer() as checkpointer:
            agent = Agent(model, model_name="scripted", checkpointer=checkpointer)
            assert await agent.unfinished(ctx)
            await agent.resume(ctx)
    finally:
        await http.aclose()
    assert sent_key == gate.idempotency_key(thread_id, "credit")
    assert recorder.keys == [sent_key]
    assert recorder.replayed == [after_commit]
    assert [c.amount_cents for c in await backoffice_client.credits(account)] == [500]
