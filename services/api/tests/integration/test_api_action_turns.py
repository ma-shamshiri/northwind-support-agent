"""Confirm and Decline buttons, background action turns and the thread event stream."""

import asyncio
import json
import sys
import uuid
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from sqlalchemy import Engine, text

from agent_core import actions
from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.security import hash_session_token, new_session_token
from northwind_api.state import AppState
from northwind_api.turn_events import ReaderTimings, follow_thread
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = pytest.mark.integration

SSE = {"Accept": "text/event-stream"}
_CHILD = Path(__file__).with_name("turn_crash_process.py")


def _credit(cents: int) -> Callable[[list[BaseMessage]], AIMessage]:
    def step(messages: list[BaseMessage]) -> AIMessage:
        result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
        invoice = json.loads(result.text.split("\n")[1])[0]["id"]
        return call(
            "issue_credit",
            f"credit_{uuid.uuid4().hex[:6]}",
            invoice_id=invoice,
            amount_cents=cents,
            reason_code="service_issue",
            amount_basis="customer_request",
        )

    return step


@dataclass
class App:
    client: httpx.AsyncClient
    state: AppState
    chat_model: ScriptedChatModel
    db_engine: Engine
    backoffice_transport: httpx.AsyncBaseTransport
    backoffice_settings: BackofficeSettings

    async def customer(self, scenario: str = "billing_question") -> dict[str, str]:
        session = await self.client.post("/v1/sessions/demo", json={"scenario": scenario})
        return {"Authorization": f"Bearer {session.json()['token']}"}

    async def thread(self, auth: dict[str, str]) -> str:
        return str((await self.client.post("/v1/threads", json={}, headers=auth)).json()["id"])

    async def proposal(self, auth: dict[str, str], thread_id: str, cents: int) -> str:
        """The agent proposes a credit; returns the request ID."""
        self.chat_model.steps += [
            call("list_invoices", "inv"),
            _credit(cents),
            respond("Shall I go ahead?", "confirmation_request"),
        ]
        response = await self.client.post(
            f"/v1/threads/{thread_id}/messages",
            json={"client_message_id": str(uuid.uuid4()), "content": "A credit please"},
            headers=auth,
        )
        [reply] = response.json()["replies"]
        assert reply["kind"] == "confirmation_request"
        return str(reply["action_request_id"])

    async def press(
        self, auth: dict[str, str], thread_id: str, request_id: str, button: str = "confirm"
    ) -> httpx.Response:
        return await self.client.post(
            f"/v1/threads/{thread_id}/action-requests/{request_id}/{button}", headers=auth
        )

    async def settled(self, thread_id: str) -> None:
        """Waits until the thread has no running turn."""
        for _ in range(200):
            with self.db_engine.connect() as conn:
                running = conn.scalar(
                    text(
                        "SELECT count(*) FROM agent_turns"
                        " WHERE thread_id = :t AND status = 'running'"
                    ),
                    {"t": thread_id},
                )
            if not running:
                return
            await asyncio.sleep(0.05)
        raise AssertionError("a turn is still running")

    def status(self, request_id: str) -> str:
        with self.db_engine.connect() as conn:
            return str(
                conn.scalar(
                    text("SELECT status FROM action_requests WHERE id = :id"), {"id": request_id}
                )
            )

    def audit(self, request_id: str) -> list[tuple[str, str]]:
        with self.db_engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT event, actor_type FROM audit_events"
                    " WHERE action_request_id = :id ORDER BY id"
                ),
                {"id": request_id},
            )
            return [(r.event, r.actor_type) for r in rows]

    async def messages(self, auth: dict[str, str], thread_id: str) -> list[dict[str, Any]]:
        listing = await self.client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
        return list(listing.json()["items"])

    async def credits(self, auth: dict[str, str]) -> list[int]:
        me = (await self.client.get("/v1/me", headers=auth)).json()
        with self.db_engine.connect() as conn:
            account = conn.scalar(
                text("SELECT backoffice_account_id FROM users WHERE id = :id"), {"id": me["id"]}
            )
        token = self.backoffice_settings.agent_token.get_secret_value()
        async with httpx.AsyncClient(
            transport=self.backoffice_transport, base_url="http://backoffice.test"
        ) as bo:
            response = await bo.get(
                f"/v1/accounts/{account}/credits", headers={"Authorization": f"Bearer {token}"}
            )
        return [c["amount_cents"] for c in response.json()]


@pytest.fixture
def short_lease(settings: Settings) -> Settings:
    return settings.model_copy(update={"turn_lease_seconds": 1.0})


@pytest.fixture
async def app(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    chat_model: ScriptedChatModel,
    knowledge: Any,
    db_engine: Engine,
) -> AsyncIterator[App]:
    application = create_app(
        settings,
        backoffice_transport=backoffice_transport,
        chat_model=chat_model,
        knowledge=knowledge,
    )
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield App(
                client,
                application.state.resources,
                chat_model,
                db_engine,
                backoffice_transport,
                backoffice_settings,
            )


async def test_the_confirm_button_runs_a_small_credit_in_a_background_turn(app: App) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)
    assert await app.credits(auth) == []

    pressed = await app.press(auth, thread_id, request_id)
    assert pressed.status_code == 200, pressed.text
    assert pressed.json()["status"] == "confirmed"
    await app.settled(thread_id)

    assert app.status(request_id) == "executed"
    assert await app.credits(auth) == [500]
    last = (await app.messages(auth, thread_id))[-1]
    assert (last["kind"], last["action_request_id"]) == ("action_result", request_id)
    assert last["content"].startswith("All set: a $5.00 service credit for your")
    assert app.audit(request_id) == [
        ("proposed", "agent"),
        ("confirmed", "customer"),
        ("executed", "agent"),
    ]
    with app.db_engine.connect() as conn:
        turn = conn.execute(
            text(
                "SELECT trigger, status, user_message_id FROM agent_turns"
                " WHERE action_request_id = :id"
            ),
            {"id": request_id},
        ).one()
    assert tuple(turn) == ("action", "completed", None)
    # Pressing again changes nothing and runs nothing.
    again = await app.press(auth, thread_id, request_id)
    assert (again.status_code, again.json()["status"]) == (200, "executed")
    await app.settled(thread_id)
    assert await app.credits(auth) == [500]


async def test_declining_a_request_that_already_ran_is_refused_not_a_failed_turn(
    app: App,
) -> None:
    """Found by the milestone C evaluation: a model that declined a credit after it had
    run made the turn fail (the request was read after its session rolled back)."""
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)
    await app.press(auth, thread_id, request_id)
    await app.settled(thread_id)
    assert app.status(request_id) == "executed"
    app.chat_model.steps += [
        call("decline_action", "dec", request_id=request_id),
        respond("That credit has already been applied.", "answer"),
    ]
    response = await app.client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": "Actually, cancel that"},
        headers=auth,
    )
    assert response.status_code in (200, 201), response.text
    reply = response.json()["replies"][-1]
    assert reply["kind"] != "apology"
    refused = next(
        m
        for m in app.chat_model.calls[-1].messages
        if isinstance(m, ToolMessage) and m.tool_call_id == "dec"
    )
    assert "no longer waiting" in refused.text
    assert "All set" in refused.text
    assert app.status(request_id) == "executed"


async def test_the_confirm_button_queues_a_large_credit_for_an_operator(app: App) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 2500)
    pressed = await app.press(auth, thread_id, request_id)
    assert pressed.json()["status"] == "pending_approval"
    last = (await app.messages(auth, thread_id))[-1]
    assert last["kind"] == "approval_pending"
    assert "waiting for a colleague's approval" in last["content"]
    assert "usually reviews these within a few hours" in last["content"]
    assert await app.credits(auth) == []
    requests = await app.client.get(f"/v1/threads/{thread_id}/action-requests", headers=auth)
    [listed] = requests.json()["items"]
    assert (listed["id"], listed["status"]) == (request_id, "pending_approval")
    assert "policy" not in listed  # operators only


async def test_the_decline_button_withdraws_and_a_later_answer_is_refused(app: App) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)
    declined = await app.press(auth, thread_id, request_id, "decline")
    assert declined.json()["status"] == "cancelled"
    assert (await app.messages(auth, thread_id))[-1]["content"].startswith("Withdrawn;")
    late = await app.press(auth, thread_id, request_id)
    assert late.status_code == 409
    assert late.json()["error"]["code"] == "action_request_not_waiting"
    assert await app.credits(auth) == []


async def test_only_the_threads_customer_can_press_the_buttons(app: App) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)

    stranger = await app.customer()
    assert (await app.press(stranger, thread_id, request_id)).status_code == 404

    with app.db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', 'op@example.com', 'x')"
            ),
            {"id": uuid.uuid4()},
        )
    token = new_session_token()
    with app.db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
                " SELECT :id, :hash, id, now() + interval '1 hour' FROM users"
                " WHERE role = 'operator'"
            ),
            {"id": uuid.uuid4(), "hash": hash_session_token(token)},
        )
    operator = {"Authorization": f"Bearer {token}"}
    assert (await app.press(operator, thread_id, request_id)).status_code == 403
    assert (await app.press(operator, thread_id, request_id, "decline")).status_code == 403
    assert app.status(request_id) == "proposed"


async def test_a_request_confirmed_while_the_thread_is_busy_runs_when_it_is_free(
    app: App,
) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)
    busy_message, busy_turn = uuid.uuid4(), uuid.uuid4()
    with app.db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :thread, 'user', 'Hi', :client)"
            ),
            {"id": busy_message, "thread": thread_id, "client": uuid.uuid4()},
        )
        conn.execute(
            text(
                "INSERT INTO agent_turns"
                " (id, thread_id, user_message_id, status, lease_owner, lease_expires_at)"
                " VALUES (:id, :thread, :message, 'running', 'elsewhere',"
                " now() + interval '1 minute')"
            ),
            {"id": busy_turn, "thread": thread_id, "message": busy_message},
        )
    pressed = await app.press(auth, thread_id, request_id)
    assert pressed.json()["status"] == "confirmed"
    await asyncio.sleep(0.2)
    assert app.status(request_id) == "confirmed"  # not run while the thread is busy

    with app.db_engine.begin() as conn:
        conn.execute(
            text("UPDATE agent_turns SET status = 'completed', finished_at = now() WHERE id = :id"),
            {"id": busy_turn},
        )
    runner = app.state.runner
    assert runner is not None
    assert await runner.kick(uuid.UUID(thread_id)) is not None
    await app.settled(thread_id)
    assert app.status(request_id) == "executed"
    assert await app.credits(auth) == [500]
    # Nothing left to run.
    assert await runner.kick(uuid.UUID(thread_id)) is None


async def test_the_thread_stream_announces_the_background_turn(app: App) -> None:
    auth = await app.customer()
    thread_id = await app.thread(auth)
    request_id = await app.proposal(auth, thread_id, 500)
    buffer = app.state.turn_events
    start = await buffer.latest_thread_id(uuid.UUID(thread_id))
    await app.press(auth, thread_id, request_id)
    await app.settled(thread_id)

    seen: list[tuple[str, dict[str, Any]]] = []
    stream = follow_thread(buffer, uuid.UUID(thread_id), start, ReaderTimings(ping_seconds=0.2))
    async with asyncio.timeout(5):
        async for chunk in stream:
            for block in chunk.decode().split("\n\n"):
                lines = dict(
                    line.partition(": ")[::2] for line in block.splitlines() if line[:1] != ":"
                )
                if "event" in lines:
                    seen.append((lines["event"], json.loads(lines["data"])))
            if any(kind == "turn.completed" for kind, _ in seen):
                break
    await stream.aclose()
    started = [data for kind, data in seen if kind == "turn.started"]
    assert [d["trigger"] for d in started] == ["action"]
    assert started[0]["action_request_id"] == request_id
    assert seen[-1][0] == "turn.completed"
    assert seen[-1][1]["turn_id"] == started[0]["turn_id"]


async def test_an_action_turn_of_a_killed_process_runs_once_after_takeover(
    short_lease: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    chat_model: ScriptedChatModel,
    knowledge: Any,
    db_engine: Engine,
) -> None:
    application = create_app(
        short_lease,
        backoffice_transport=backoffice_transport,
        chat_model=chat_model,
        knowledge=knowledge,
    )
    async with application.router.lifespan_context(application):
        transport = httpx.ASGITransport(app=application, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            app = App(
                client,
                application.state.resources,
                chat_model,
                db_engine,
                backoffice_transport,
                backoffice_settings,
            )
            session = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
            token = session.json()["token"]
            auth = {"Authorization": f"Bearer {token}"}
            thread_id = await app.thread(auth)
            request_id = await app.proposal(auth, thread_id, 500)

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
                "request_id": request_id,
                "button": True,
            }
            stdout, stderr = await asyncio.wait_for(
                child.communicate(json.dumps(arguments).encode()), timeout=60
            )
            assert child.returncode == 17, stderr.decode()[-2000:]
            sent_key = stdout.decode().strip()
            assert app.status(request_id) == "confirmed"  # sent, but not recorded

            with db_engine.connect() as conn:
                turn_id = conn.scalar(
                    text("SELECT id FROM agent_turns WHERE action_request_id = :id"),
                    {"id": request_id},
                )
            # A reconnecting client follows the dead turn and takes it over once its
            # lease has run out.
            async with asyncio.timeout(20):
                body = (
                    await client.get(
                        f"/v1/threads/{thread_id}/turns/{turn_id}/events", headers=auth
                    )
                ).text
            assert "turn.restarted" in body
            assert app.status(request_id) == "executed"
            assert await app.credits(auth) == [500]
            assert sent_key == actions.action_key(uuid.UUID(request_id))
            with db_engine.connect() as conn:
                turn = conn.execute(
                    text("SELECT status, attempt FROM agent_turns WHERE id = :id"),
                    {"id": turn_id},
                ).one()
            assert tuple(turn) == ("completed", 2)
