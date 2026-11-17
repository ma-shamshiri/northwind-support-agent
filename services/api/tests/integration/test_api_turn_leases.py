"""Turn leases: one runner per turn, takeover after a process dies, and shutdown.

The central test kills a process running a turn right after the backoffice committed
a credit (turn_crash_process.py), then takes the turn over through the API: the client
sees "turn restarted" and a complete reply, and the backoffice has one credit.
"""

import asyncio
import contextlib
import json
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from agent_core import actions
from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api import leases, turns
from northwind_api.config import Settings
from northwind_api.leases import LeaseLostError
from northwind_api.main import create_app
from northwind_api.models import AgentTurn, Message
from northwind_api.runner import TurnRunner
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = pytest.mark.integration

SSE = {"Accept": "text/event-stream"}


@dataclass(frozen=True)
class Event:
    id: str
    type: str
    data: dict[str, Any]


def parse(body: str) -> list[Event]:
    # Test modules cannot import each other here; same parser as test_api_streaming.
    events: list[Event] = []
    for block in body.split("\n\n"):
        fields = dict(
            line.partition(": ")[::2] for line in block.splitlines() if line and line[0] != ":"
        )
        if fields:
            events.append(Event(fields["id"], fields["event"], json.loads(fields["data"])))
    return events


_CHILD = Path(__file__).with_name("turn_crash_process.py")

ClientFactory = Callable[..., Any]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _session(client: httpx.AsyncClient, scenario: str = "billing_question") -> str:
    response = await client.post("/v1/sessions/demo", json={"scenario": scenario})
    assert response.status_code == 201, response.text
    token: str = response.json()["token"]
    return token


async def _thread(client: httpx.AsyncClient, auth: dict[str, str]) -> str:
    thread_id: str = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    return thread_id


@pytest.fixture
def short_lease(settings: Settings) -> Settings:
    return settings.model_copy(update={"turn_lease_seconds": 1.0})


@pytest.fixture
async def sessions(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine: AsyncEngine = create_async_engine(settings.database_url.get_secret_value())
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


class _RecordCredits(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.keys: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/credits"):
            self.keys.append(request.headers["Idempotency-Key"])
        return await self.inner.handle_async_request(request)


def _credit_on_first_invoice(messages: list[BaseMessage]) -> AIMessage:
    result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
    invoice = json.loads(result.text.split("\n")[1])[0]["id"]
    return call(
        "issue_credit",
        "credit",
        invoice_id=invoice,
        amount_cents=500,
        reason_code="service_issue",
        amount_basis="customer_request",
    )


async def _running_turn(engine: Engine, thread_id: str) -> tuple[str, int]:
    with engine.connect() as conn:
        row = conn.execute(
            text("SELECT id, attempt FROM agent_turns WHERE thread_id = :t AND status = 'running'"),
            {"t": thread_id},
        ).one()
    return str(row.id), int(row.attempt)


# --- Takeover after a killed process ------------------------------------------------


async def test_a_turn_of_a_killed_process_is_taken_over_with_one_side_effect(
    short_lease: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    db_engine: Engine,
) -> None:
    recorder = _RecordCredits(backoffice_transport)
    chat_model.steps += [
        # This process proposes the credit; the child process confirms it.
        call("list_invoices", "inv"),
        _credit_on_first_invoice,
        respond("I can credit $5.00. Shall I go ahead?", "confirmation_request"),
        # What the model says once the taken-over run continues after the credit.
        respond("Your $5 credit has been applied.", "action_result"),
    ]
    async with client_for(short_lease, recorder) as client:
        token = await _session(client)
        auth = _bearer(token)
        thread_id = await _thread(client, auth)
        proposal = await client.post(
            f"/v1/threads/{thread_id}/messages",
            json={"client_message_id": str(uuid.uuid4()), "content": "Credit $5 for yesterday"},
            headers=auth,
        )
        [asked] = proposal.json()["replies"]
        request_id = asked["action_request_id"]
        assert asked["kind"] == "confirmation_request"
        client_message_id = str(uuid.uuid4())

        child = await asyncio.create_subprocess_exec(
            sys.executable,
            str(_CHILD),
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        arguments = {
            "database_url": short_lease.database_url.get_secret_value(),
            "redis_url": short_lease.redis_url.get_secret_value(),
            "backoffice_database_url": backoffice_settings.database_url.get_secret_value(),
            "agent_token": backoffice_settings.agent_token.get_secret_value(),
            "admin_token": backoffice_settings.admin_token.get_secret_value(),
            "provisioner_token": backoffice_settings.provisioner_token.get_secret_value(),
            "lease_seconds": 1.0,
            "token": token,
            "thread_id": thread_id,
            "client_message_id": client_message_id,
            "content": "Yes please",
            "request_id": request_id,
        }
        stdout, stderr = await asyncio.wait_for(
            child.communicate(json.dumps(arguments).encode()), timeout=60
        )
        assert child.returncode == 17, stderr.decode()[-2000:]
        sent_key = stdout.decode().strip()

        turn_id, attempt = await _running_turn(db_engine, thread_id)
        assert attempt == 1
        url = f"/v1/threads/{thread_id}/turns/{turn_id}/events"
        with db_engine.connect() as conn:
            still_held = conn.execute(
                text("SELECT lease_expires_at > now() FROM agent_turns WHERE id = :id"),
                {"id": turn_id},
            ).scalar_one()
        # The client reconnects at once, before the dead process's lease has run out:
        # its reader waits, then takes the turn over when the lease expires.
        assert still_held
        async with asyncio.timeout(20):
            events = parse((await client.get(url, headers=auth)).text)

    types = [e.type for e in events]
    restarted = types.index("turn.restarted")
    # Before: what the dead process published (attempt 1). After: attempt 2 only.
    assert types[0] == "turn.started"
    assert all(e.data["attempt"] == 1 for e in events[:restarted])
    assert all(e.data["attempt"] == 2 for e in events[restarted:])
    assert types[-1] == "turn.completed"
    completed = events[-1].data
    assert completed["status"] == "completed"
    [reply] = completed["replies"]
    assert reply["content"] == "Your $5 credit has been applied."
    assert reply["kind"] == "action_result"
    text_after = "".join(e.data["text"] for e in events[restarted:] if e.type == "reply.delta")
    assert text_after == reply["content"]

    with db_engine.connect() as conn:
        account = conn.execute(
            text(
                "SELECT u.backoffice_account_id FROM users u JOIN threads t ON t.owner_id = u.id"
                " WHERE t.id = :t"
            ),
            {"t": thread_id},
        ).scalar_one()
        turn = conn.execute(
            text("SELECT status, attempt FROM agent_turns WHERE id = :id"), {"id": turn_id}
        ).one()
    assert tuple(turn) == ("completed", 2)
    async with httpx.AsyncClient(
        transport=backoffice_transport, base_url="http://backoffice.test"
    ) as bo:
        credits = await bo.get(
            f"/v1/accounts/{account}/credits",
            headers=_bearer(backoffice_settings.agent_token.get_secret_value()),
        )
    # One credit: the taken-over run resent it with the same key, and the backoffice
    # replayed its stored result instead of crediting again.
    assert [c["amount_cents"] for c in credits.json()] == [500]
    expected = actions.action_key(uuid.UUID(request_id))
    assert sent_key == expected
    assert recorder.keys == [expected]


# --- The lease itself ---------------------------------------------------------------


async def _new_turn(
    client: httpx.AsyncClient, db_engine: Engine, *, expired: bool, attempt: int = 1
) -> tuple[str, str, dict[str, str]]:
    """A running turn with a lease held by another process, as if it crashed."""
    auth = _bearer(await _session(client))
    thread_id = await _thread(client, auth)
    message_id = uuid.uuid4()
    turn_id = uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :thread, 'user', 'Hello', :client)"
            ),
            {"id": message_id, "thread": thread_id, "client": uuid.uuid4()},
        )
        conn.execute(
            text(
                "INSERT INTO agent_turns"
                " (id, thread_id, user_message_id, status, lease_owner, lease_expires_at, attempt)"
                " VALUES (:id, :thread, :message, 'running', 'dead-process',"
                " now() + make_interval(secs => :offset), :attempt)"
            ),
            {
                "id": turn_id,
                "thread": thread_id,
                "message": message_id,
                "offset": -5 if expired else 60,
                "attempt": attempt,
            },
        )
    return str(turn_id), thread_id, auth


async def test_takeover_only_after_expiry_and_only_once(
    client: httpx.AsyncClient, db_engine: Engine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    held, _, _ = await _new_turn(client, db_engine, expired=False)
    async with sessions() as db:
        assert await leases.take_over(db, uuid.UUID(held), "me", 15) is None

    expired, _, _ = await _new_turn(client, db_engine, expired=True)

    # Many processes notice at once; Postgres lets exactly one change the row.
    async def attempt(owner: str) -> int | None:
        async with sessions() as db:
            return await leases.take_over(db, uuid.UUID(expired), owner, 15)

    results = await asyncio.gather(*(attempt(f"process-{i}") for i in range(8)))
    assert sorted(r for r in results if r is not None) == [2]
    assert results.count(None) == 7
    # And the winner's fresh lease blocks everyone else.
    async with sessions() as db:
        assert await leases.take_over(db, uuid.UUID(expired), "late", 15) is None


async def test_an_old_attempt_can_neither_write_nor_store(
    client: httpx.AsyncClient, db_engine: Engine, sessions: async_sessionmaker[AsyncSession]
) -> None:
    turn_id, thread_id, _ = await _new_turn(client, db_engine, expired=True)
    async with sessions() as db:
        assert await leases.take_over(db, uuid.UUID(turn_id), "new-owner", 15) == 2
        # The new owner holds it; the dead process's attempt does not.
        assert await leases.holds(db, uuid.UUID(turn_id), "new-owner", 2)
        assert not await leases.holds(db, uuid.UUID(turn_id), "dead-process", 1)
        turn = await db.get(AgentTurn, uuid.UUID(turn_id))
        assert turn is not None
        message = await db.get(Message, turn.user_message_id)
        assert message is not None
        # Attempt 1 finishing late: its reply is rolled back, nothing is stored.
        with pytest.raises(LeaseLostError):
            await turns.abandon(db, turn, 1, message)
    with db_engine.connect() as conn:
        replies = conn.execute(
            text("SELECT count(*) FROM messages WHERE thread_id = :t AND role = 'assistant'"),
            {"t": thread_id},
        ).scalar_one()
        status = conn.execute(
            text("SELECT status, attempt FROM agent_turns WHERE id = :id"), {"id": turn_id}
        ).one()
    assert replies == 0
    assert tuple(status) == ("running", 2)


async def test_a_turn_taken_over_too_often_ends_with_an_apology(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    turn_id, thread_id, auth = await _new_turn(client, db_engine, expired=True, attempt=3)
    events = parse(
        (await client.get(f"/v1/threads/{thread_id}/turns/{turn_id}/events", headers=auth)).text
    )
    assert [e.type for e in events][-2:] == ["turn.restarted", "turn.completed"]
    assert events[-1].data["status"] == "failed"
    assert events[-1].data["replies"][0]["kind"] == "apology"
    with db_engine.connect() as conn:
        row = conn.execute(
            text("SELECT status, error_code, attempt FROM agent_turns WHERE id = :id"),
            {"id": turn_id},
        ).one()
    assert tuple(row) == ("failed", "abandoned", 4)


async def test_a_live_lease_is_never_taken_over_and_blocks_new_messages(
    client: httpx.AsyncClient, db_engine: Engine, chat_model: ScriptedChatModel
) -> None:
    turn_id, thread_id, auth = await _new_turn(client, db_engine, expired=False)
    calls = len(chat_model.calls)
    other = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": "Hello?"},
        headers=auth,
    )
    assert other.status_code == 409
    assert other.json()["error"]["details"] == [{"turn_id": turn_id}]
    _, attempt = await _running_turn(db_engine, thread_id)
    assert attempt == 1
    assert len(chat_model.calls) == calls


# --- A process that loses its lease stops ----------------------------------------------


async def test_a_runner_that_loses_its_lease_stops_and_stores_nothing(
    short_lease: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    db_engine: Engine,
) -> None:
    started = asyncio.Event()
    never = asyncio.Event()

    async def stuck(messages: list[BaseMessage]) -> AIMessage:
        started.set()
        await never.wait()
        raise AssertionError("unreachable")

    chat_model.steps += [stuck]
    async with client_for(short_lease) as client:
        auth = _bearer(await _session(client))
        thread_id = await _thread(client, auth)
        post = asyncio.create_task(
            client.post(
                f"/v1/threads/{thread_id}/messages",
                json={"client_message_id": str(uuid.uuid4()), "content": "Hi"},
                headers={**auth, **SSE},
            )
        )
        async with asyncio.timeout(10):
            await started.wait()
            turn_id, _ = await _running_turn(db_engine, thread_id)
            # Another process took the turn (as if this one had stalled).
            with db_engine.begin() as conn:
                conn.execute(
                    text(
                        "UPDATE agent_turns SET lease_owner = 'other', attempt = 2,"
                        " lease_expires_at = now() + interval '1 minute' WHERE id = :id"
                    ),
                    {"id": turn_id},
                )
            # The heartbeat notices within a third of the lease and stops the turn.
            work = next(t for t in asyncio.all_tasks() if t.get_name() == f"agent-turn-{turn_id}")
            with contextlib.suppress(asyncio.CancelledError):
                await work
            assert work.cancelled()
        post.cancel()
    with db_engine.connect() as conn:
        replies = conn.execute(
            text("SELECT count(*) FROM messages WHERE thread_id = :t AND role = 'assistant'"),
            {"t": thread_id},
        ).scalar_one()
        row = conn.execute(
            text("SELECT status, attempt, lease_owner FROM agent_turns WHERE id = :id"),
            {"id": turn_id},
        ).one()
    assert replies == 0
    assert tuple(row) == ("running", 2, "other")


@pytest.mark.parametrize(
    ("change", "stopped"),
    [
        # This attempt stored the turn just before the renewal: it must go on to publish
        # turn.completed (a live call waited 86 s for it when this cancelled the work).
        ("status = 'completed', finished_at = now(), lease_expires_at = NULL", False),
        ("lease_owner = 'other', attempt = 2", True),  # taken over: stop
    ],
)
async def test_a_failed_renewal_stops_the_work_only_if_the_turn_was_taken(
    client: httpx.AsyncClient,
    db_engine: Engine,
    sessions: async_sessionmaker[AsyncSession],
    change: str,
    stopped: bool,
) -> None:
    turn_id, _, _ = await _new_turn(client, db_engine, expired=False)
    with db_engine.begin() as conn:
        conn.execute(text(f"UPDATE agent_turns SET {change} WHERE id = :id"), {"id": turn_id})  # noqa: S608 - fixed test values
    runner = TurnRunner(
        agent=cast(Any, None),
        sessions=sessions,
        buffer=cast(Any, None),
        context_for=cast(Any, None),
        timeout_seconds=30,
        lease_seconds=0.3,
        owner="dead-process",
    )
    work = asyncio.create_task(asyncio.sleep(10))
    lost = asyncio.Event()

    async with asyncio.timeout(5):
        await runner._heartbeat(uuid.UUID(turn_id), 1, work, lost)
    with contextlib.suppress(asyncio.CancelledError, TimeoutError):
        await asyncio.wait_for(asyncio.shield(work), 0.1)  # settles a cancellation

    assert (lost.is_set(), work.cancelled()) == (stopped, stopped)
    work.cancel()


# --- Graceful shutdown ---------------------------------------------------------------


async def test_shutdown_finishes_quick_turns_and_releases_the_rest(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    chat_model: ScriptedChatModel,
    knowledge: Any,
    db_engine: Engine,
) -> None:
    quick_started, stuck_started = asyncio.Event(), asyncio.Event()
    finish_quick, never = asyncio.Event(), asyncio.Event()

    async def quick(messages: list[BaseMessage]) -> AIMessage:
        quick_started.set()
        await finish_quick.wait()
        return respond("Done in time.", call_id="quick")

    async def stuck(messages: list[BaseMessage]) -> AIMessage:
        stuck_started.set()
        await never.wait()
        raise AssertionError("unreachable")

    chat_model.steps += [quick, stuck]
    # Built here rather than with client_for, to reach the app's runner.
    app = create_app(
        settings,
        backoffice_transport=backoffice_transport,
        chat_model=chat_model,
        knowledge=knowledge,
    )
    async with app.router.lifespan_context(app):
        runner = app.state.resources.runner
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = _bearer(await _session(client))
            threads = [await _thread(client, auth) for _ in range(2)]

            def say(thread_id: str) -> "asyncio.Task[httpx.Response]":
                return asyncio.create_task(
                    client.post(
                        f"/v1/threads/{thread_id}/messages",
                        json={"client_message_id": str(uuid.uuid4()), "content": "Hi"},
                        headers={**auth, **SSE},
                    )
                )

            async with asyncio.timeout(10):
                streams = [say(threads[0])]
                await quick_started.wait()
                streams.append(say(threads[1]))
                await stuck_started.wait()
                quick_turn, _ = await _running_turn(db_engine, threads[0])
                stuck_turn, _ = await _running_turn(db_engine, threads[1])

                # Shutdown begins; the quick turn finishes within the grace time.
                asyncio.get_running_loop().call_later(0.3, finish_quick.set)
                await runner.shutdown(1.0)

                refused = await client.post(
                    f"/v1/threads/{threads[0]}/messages",
                    json={"client_message_id": str(uuid.uuid4()), "content": "More"},
                    headers=auth,
                )
            for stream in streams:
                stream.cancel()

    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "shutting_down"
    assert refused.headers["retry-after"] == "2"
    with db_engine.connect() as conn:
        rows = {
            str(r.id): r
            for r in conn.execute(
                text(
                    "SELECT id, status, attempt, lease_expires_at <= now() AS released"
                    " FROM agent_turns WHERE id IN (:a, :b)"
                ),
                {"a": quick_turn, "b": stuck_turn},
            )
        }
    assert rows[quick_turn].status == "completed"
    # Still running, but free to take over at once rather than in 15 seconds.
    assert (rows[stuck_turn].status, rows[stuck_turn].attempt) == ("running", 1)
    assert rows[stuck_turn].released
