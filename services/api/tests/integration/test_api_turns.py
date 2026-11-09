"""Agent turns through the API with the scripted model and the in-process backoffice."""

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from pydantic import SecretStr
from sqlalchemy import Engine, text

from agent_core import actions
from agent_core.context import KnowledgeHit
from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.security import hash_session_token, new_session_token
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = pytest.mark.integration

ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _customer(client: httpx.AsyncClient, scenario: str) -> dict[str, str]:
    response = await client.post("/v1/sessions/demo", json={"scenario": scenario})
    assert response.status_code == 201, response.text
    return _bearer(response.json()["token"])


async def _thread(client: httpx.AsyncClient, auth: dict[str, str]) -> str:
    response = await client.post("/v1/threads", json={}, headers=auth)
    thread_id: str = response.json()["id"]
    return thread_id


async def _say(
    client: httpx.AsyncClient,
    auth: dict[str, str],
    thread_id: str,
    content: str,
    client_id: str | None = None,
) -> httpx.Response:
    body = {"client_message_id": client_id or str(uuid.uuid4()), "content": content}
    return await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)


def _tool_text(messages: list[BaseMessage], call_id: str) -> str:
    for message in messages:
        if isinstance(message, ToolMessage) and message.tool_call_id == call_id:
            return message.text
    raise AssertionError(f"no result for {call_id}")


def _confirm(call_id: str) -> Callable[[list[BaseMessage]], AIMessage]:
    """Confirms the request the latest proposal returned."""

    def step(messages: list[BaseMessage]) -> AIMessage:
        for message in reversed(messages):
            if isinstance(message, ToolMessage) and "awaiting_confirmation" in message.text:
                request_id = json.loads(message.text.split("\n")[1])["request_id"]
                return call("confirm_action", call_id, request_id=request_id)
        raise AssertionError("no proposal to confirm")

    return step


def _credit(call_id: str, cents: int) -> Callable[[list[BaseMessage]], AIMessage]:
    def step(messages: list[BaseMessage]) -> AIMessage:
        invoice = json.loads(_tool_text(messages, "inv").split("\n")[1])[0]["id"]
        return call(
            "issue_credit",
            call_id,
            invoice_id=invoice,
            amount_cents=cents,
            reason_code="service_issue",
            amount_basis="customer_request",
        )

    return step


async def test_a_turn_answers_with_citations_and_stores_usage(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, knowledge: Any, db_engine: Engine
) -> None:
    knowledge.hits = [
        KnowledgeHit(
            "evening-disconnects",
            "check-the-connection-history",
            "Disconnects at the same time every evening",
            "Check the connection history",
            0.71,
            "Look at when the drops happen.",
        )
    ]
    chat_model.steps += [
        call("search_knowledge", "s", query="drops every evening"),
        call("get_device_status", "d", days=14),
        respond(
            "Your connection drops between 19:00 and 23:00 every evening.",
            citations=[
                {
                    "document_id": "evening-disconnects",
                    "section_slug": "check-the-connection-history",
                }
            ],
        ),
    ]
    auth = await _customer(client, "evening_disconnects")
    thread_id = await _thread(client, auth)
    response = await _say(client, auth, thread_id, "My internet drops every evening")
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["user_message"]["content"] == "My internet drops every evening"
    [reply] = body["replies"]
    assert reply["role"] == "assistant"
    assert reply["kind"] == "answer"
    assert reply["citations"] == [
        {
            "document_id": "evening-disconnects",
            "section_slug": "check-the-connection-history",
            "title": "Disconnects at the same time every evening",
            "section": "Check the connection history",
            "excerpt": "Look at when the drops happen.",
        }
    ]
    # The device history came from the session's own sandbox account.
    assert '"disconnects": 41' in _tool_text(chat_model.calls[2].messages, "d")
    with db_engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT model, input_tokens, output_tokens, embedding_tokens"
                " FROM messages WHERE id = :id"
            ),
            {"id": reply["id"]},
        ).one()
        status = conn.execute(text("SELECT status FROM agent_turns")).scalar_one()
    assert row.model == "scripted"
    assert row.input_tokens > 0
    assert (row.output_tokens, row.embedding_tokens) == (60, 3)
    assert status == "completed"
    # Token usage is stored, not shown to the customer.
    assert "tokens" not in json.dumps(reply)


async def test_tools_use_the_session_account_never_a_model_argument(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel
) -> None:
    other = await _customer(client, "area_outage")
    other_me = (await client.get("/v1/me", headers=other)).json()
    chat_model.steps += [
        call("get_account_summary", "own"),
        call("get_account_summary", "theirs", account_id=other_me["id"]),
        respond("Here is your account."),
    ]
    auth = await _customer(client, "evening_disconnects")
    response = await _say(client, auth, await _thread(client, auth), "Show my account")
    assert response.status_code == 201
    seen = chat_model.calls[2].messages
    assert "Dana Reyes" in _tool_text(seen, "own")
    assert 'status="invalid_arguments"' in _tool_text(seen, "theirs")


async def test_a_retried_message_never_runs_a_second_turn(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    auth = await _customer(client, "billing_question")
    thread_id = await _thread(client, auth)
    client_id = str(uuid.uuid4())
    first = await _say(client, auth, thread_id, "What is my bill?", client_id)
    calls_after_first = len(chat_model.calls)
    again = await _say(client, auth, thread_id, "What is my bill?", client_id)
    assert (first.status_code, again.status_code) == (201, 200)
    assert again.json() == first.json()
    assert len(chat_model.calls) == calls_after_first
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM agent_turns")) == 1


async def test_a_turn_past_its_deadline_gets_an_apology(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    db_engine: Engine,
    caplog: pytest.LogCaptureFixture,
) -> None:
    async def slow(messages: object) -> AIMessage:
        await asyncio.sleep(5)
        return respond("Too late.")

    chat_model.steps.append(slow)
    quick = settings.model_copy(update={"agent_turn_timeout_seconds": 0.3})
    async with client_for(quick) as client:
        auth = await _customer(client, "billing_question")
        with caplog.at_level(logging.WARNING):
            response = await _say(client, auth, await _thread(client, auth), "Hello")
    assert response.status_code == 201
    [reply] = response.json()["replies"]
    assert reply["kind"] == "apology"
    assert reply["content"].startswith("Sorry, something went wrong")
    assert "timed out" in caplog.text
    with db_engine.connect() as conn:
        turn = conn.execute(text("SELECT status, error_code FROM agent_turns")).one()
    assert tuple(turn) == ("failed", "timeout")


async def test_a_failing_model_gives_an_apology_not_a_stack_trace(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    chat_model.steps.append(RuntimeError("provider exploded with secret detail"))
    auth = await _customer(client, "billing_question")
    response = await _say(client, auth, await _thread(client, auth), "Hello")
    assert response.status_code == 201
    assert response.json()["replies"][0]["kind"] == "apology"
    assert "exploded" not in response.text
    assert "Traceback" not in response.text
    with db_engine.connect() as conn:
        turn = conn.execute(text("SELECT status, error_code FROM agent_turns")).one()
    assert tuple(turn) == ("failed", "RuntimeError")


async def test_an_abandoned_turn_is_closed_and_the_thread_continues(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    auth = await _customer(client, "billing_question")
    thread_id = await _thread(client, auth)
    client_id = uuid.uuid4()
    message_id = uuid.uuid4()
    # A process died mid-turn ten minutes ago: its turn is still "running".
    with db_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :thread, 'user', 'Hello', :client)"
            ),
            {"id": message_id, "thread": thread_id, "client": client_id},
        )
        conn.execute(
            text(
                "INSERT INTO agent_turns (id, thread_id, user_message_id, status, started_at)"
                " VALUES (:id, :thread, :message, 'running', now() - interval '10 minutes')"
            ),
            {"id": uuid.uuid4(), "thread": thread_id, "message": message_id},
        )
    retry = await _say(client, auth, thread_id, "Hello", str(client_id))
    assert retry.status_code == 200
    assert retry.json()["replies"][0]["kind"] == "apology"
    next_message = await _say(client, auth, thread_id, "Are you there?")
    assert next_message.status_code == 201
    with db_engine.connect() as conn:
        rows = conn.execute(text("SELECT status, error_code FROM agent_turns ORDER BY started_at"))
        assert [tuple(r) for r in rows] == [("failed", "abandoned"), ("completed", None)]


async def test_a_session_without_a_sandbox_cannot_chat(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    # A demo user created before M5 has no sandbox account.
    token = new_session_token()
    user_id, thread_id = uuid.uuid4(), uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users (id, role) VALUES (:id, 'demo_customer')"), {"id": user_id}
        )
        conn.execute(
            text(
                "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
                " VALUES (:id, :hash, :user, now() + interval '1 hour')"
            ),
            {"id": uuid.uuid4(), "hash": hash_session_token(token), "user": user_id},
        )
        conn.execute(
            text("INSERT INTO threads (id, owner_id) VALUES (:id, :owner)"),
            {"id": thread_id, "owner": user_id},
        )
    response = await _say(client, _bearer(token), str(thread_id), "Hello")
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "no_sandbox"


async def test_without_a_model_messages_are_refused_and_not_stored(
    settings: Settings, backoffice_transport: httpx.AsyncBaseTransport, db_engine: Engine
) -> None:
    app = create_app(settings, backoffice_transport=backoffice_transport)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth = await _customer(client, "billing_question")
            response = await _say(client, auth, await _thread(client, auth), "Hello")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "agent_unavailable"
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM messages")) == 0


async def test_a_handoff_is_recorded(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    chat_model.steps += [
        call("request_human_handoff", "h", reason="customer_request", summary="Wants a person."),
        respond("A colleague will take over.", "handoff"),
    ]
    auth = await _customer(client, "billing_question")
    response = await _say(client, auth, await _thread(client, auth), "I want a human")
    assert response.json()["replies"][0]["kind"] == "handoff"
    with db_engine.connect() as conn:
        row = conn.execute(text("SELECT reason, summary FROM handoff_requests")).one()
    assert tuple(row) == ("customer_request", "Wants a person.")


class _CrashOnFirstCredit(httpx.AsyncBaseTransport):
    """The first credit request ends the turn with an error, as a crash while the
    confirmed action runs would: before the backoffice sees it, or after it committed."""

    def __init__(self, inner: httpx.AsyncBaseTransport, *, after_commit: bool) -> None:
        self.inner = inner
        self.after_commit = after_commit
        self.keys: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/credits"):
            self.keys.append(request.headers["Idempotency-Key"])
            if len(self.keys) == 1:
                if self.after_commit:
                    await (await self.inner.handle_async_request(request)).aread()
                raise RuntimeError("simulated crash while the action runs")
        return await self.inner.handle_async_request(request)


@pytest.mark.parametrize("after_commit", [False, True], ids=["before-send", "after-commit"])
async def test_an_interrupted_write_is_completed_and_shown_before_the_next_reply(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    db_engine: Engine,
    after_commit: bool,
) -> None:
    crashing = _CrashOnFirstCredit(backoffice_transport, after_commit=after_commit)
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit("credit", 500),
        respond("I can credit $5.00. Shall I go ahead?", "confirmation_request"),
        # The customer confirms; the action crashes while it runs.
        _confirm("ok"),
        # Resuming that turn at the next message: the confirmation continues, the
        # credit runs once, and the model reports it.
        respond("The $5 credit from your request has now been applied.", "action_result"),
        # The next message's own turn.
        respond("Anything else I can help with?"),
    ]
    async with client_for(settings, crashing) as client:
        auth = await _customer(client, "billing_question")
        thread_id = await _thread(client, auth)
        proposal = await _say(client, auth, thread_id, "Please credit $5 for yesterday")
        [asked] = proposal.json()["replies"]
        assert asked["kind"] == "confirmation_request"
        request_id = asked["action_request_id"]

        confirmed = await _say(client, auth, thread_id, "Yes please")
        [apology] = confirmed.json()["replies"]
        assert apology["kind"] == "apology"
        assert "If I had started an action" in apology["content"]
        # The request stayed confirmed, so the end of that turn started it in a
        # background turn: the credit runs without waiting for the customer.
        await _until_no_running_turn(db_engine, thread_id)

        later = await _say(client, auth, thread_id, "Hello again")
        assert later.status_code == 201
        resumed, reply = later.json()["replies"]
        assert resumed["content"] == (
            "Before we continue, about your earlier message: "
            "The $5 credit from your request has now been applied."
        )
        assert (resumed["kind"], resumed["action_request_id"]) == ("action_result", request_id)
        assert reply["content"] == "Anything else I can help with?"

        listing = await client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
        items = listing.json()["items"]
        assert [m["kind"] for m in items] == [
            None,
            "confirmation_request",
            None,
            "apology",
            "action_result",  # the background turn's report
            None,
            "action_result",
            "answer",
        ]
        assert items[4]["content"].startswith("All set: a $5.00 service credit on your invoice")
        assert items[4]["action_request_id"] == request_id
        me = (await client.get("/v1/me", headers=auth)).json()
    # One credit, sent with the request's key both times.
    expected = actions.action_key(uuid.UUID(request_id))
    assert crashing.keys == [expected, expected]
    account_id = await _account_of(me["id"], settings)
    async with httpx.AsyncClient(
        transport=backoffice_transport, base_url="http://backoffice.test"
    ) as bo:
        credits = await bo.get(
            f"/v1/accounts/{account_id}/credits",
            headers=_bearer(backoffice_settings.agent_token.get_secret_value()),
        )
    assert [c["amount_cents"] for c in credits.json()] == [500]


async def _until_no_running_turn(db_engine: Engine, thread_id: str) -> None:
    for _ in range(100):
        with db_engine.connect() as conn:
            running = conn.scalar(
                text(
                    "SELECT count(*) FROM agent_turns WHERE thread_id = :t AND status = 'running'"
                ),
                {"t": thread_id},
            )
        if not running:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("a turn is still running")


async def _account_of(user_id: str, settings: Settings) -> str:
    from sqlalchemy import create_engine

    engine = create_engine(settings.database_url.get_secret_value())
    try:
        with engine.connect() as conn:
            return str(
                conn.execute(
                    text("SELECT backoffice_account_id FROM users WHERE id = :id"),
                    {"id": user_id},
                ).scalar_one()
            )
    finally:
        engine.dispose()


def test_settings_never_print_the_agent_token() -> None:
    token = "agent-token-not-real-0123456789abcdef"
    settings = Settings.model_validate(
        {
            "database_url": "postgresql+psycopg://u@127.0.0.1/d",
            "redis_url": "redis://127.0.0.1/0",
            "backoffice_url": "http://127.0.0.1:8001",
            "backoffice_provisioner_token": "provisioner-token-not-real-01234",
            "backoffice_agent_token": token,
            "openai_api_key": SecretStr("sk-test-not-real"),
        }
    )
    assert token not in repr(settings)
    assert "sk-test-not-real" not in repr(settings)
