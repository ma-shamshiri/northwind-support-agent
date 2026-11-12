"""Retention and the worker's jobs, against the API database and an in-process backoffice.

Both retention paths: a demo user without action requests is deleted entirely; one with
requests keeps the user, the requests and the audit trail, and loses its conversation.
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import URL

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api import retention
from northwind_api.config import Settings
from northwind_api.main import resources
from northwind_api.state import AppState
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_worker import jobs

pytestmark = pytest.mark.integration

ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]
SECRET = "my neighbour Bob Smith keeps cutting my cable"


@pytest.fixture
async def state(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    chat_model: ScriptedChatModel,
    knowledge: Any,
) -> AsyncIterator[AppState]:
    async with resources(
        settings,
        backoffice_transport=backoffice_transport,
        chat_model=chat_model,
        knowledge=knowledge,
    ) as built:
        yield built


async def _customer(client: httpx.AsyncClient) -> tuple[dict[str, str], str, str]:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    body = created.json()
    auth = {"Authorization": f"Bearer {body['token']}"}
    thread = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    return auth, thread, body["user"]["id"]


async def _say(client: httpx.AsyncClient, auth: dict[str, str], thread: str, text_: str) -> None:
    response = await client.post(
        f"/v1/threads/{thread}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": text_},
        headers=auth,
    )
    assert response.status_code == 201, response.text


def _age(db_engine: Engine, user_id: str, days: int = 10) -> None:
    """As if the user had been created `days` ago and their sessions had run out."""
    with db_engine.begin() as db:
        db.execute(
            text("UPDATE users SET created_at = now() - make_interval(days => :d) WHERE id = :u"),
            {"d": days, "u": user_id},
        )
        db.execute(
            text(
                "UPDATE sessions SET expires_at = now() - make_interval(days => :d)"
                " WHERE user_id = :u"
            ),
            {"d": days - 2, "u": user_id},
        )


def _account(db_engine: Engine, user_id: str) -> str | None:
    with db_engine.connect() as db:
        account = db.scalar(
            text("SELECT backoffice_account_id FROM users WHERE id = :u"), {"u": user_id}
        )
    return str(account) if account else None


async def _sandbox_exists(
    transport: httpx.AsyncBaseTransport, settings: BackofficeSettings, account: str
) -> bool:
    async with httpx.AsyncClient(transport=transport, base_url="http://bo") as bo:
        response = await bo.get(
            f"/v1/accounts/{account}",
            headers={"Authorization": f"Bearer {settings.agent_token.get_secret_value()}"},
        )
    return response.status_code == 200


def _checkpoints(db_engine: Engine, thread: str) -> int:
    with db_engine.connect() as db:
        return int(
            db.scalar(
                text("SELECT count(*) FROM agent_checkpoints.checkpoints WHERE thread_id = :t"),
                {"t": thread},
            )
            or 0
        )


def _credit(messages: list[BaseMessage]) -> AIMessage:
    for message in messages:
        if isinstance(message, ToolMessage) and message.tool_call_id == "inv":
            invoice = json.loads(message.text.split("\n")[1])[0]["id"]
            return call(
                "issue_credit",
                "credit",
                invoice_id=invoice,
                amount_cents=500,
                reason_code="service_issue",
                amount_basis="customer_request",
                note="The customer says their neighbour Bob Smith keeps cutting the cable.",
            )
    raise AssertionError("no invoices")


async def test_a_user_without_requests_is_deleted_entirely(
    settings: Settings,
    client_for: ClientFactory,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    db_engine: Engine,
    state: AppState,
) -> None:
    async with client_for(settings) as client:
        auth, thread, user_id = await _customer(client)
        await _say(client, auth, thread, SECRET)
    account = _account(db_engine, user_id)
    assert account is not None
    assert _checkpoints(db_engine, thread) > 0
    _age(db_engine, user_id)

    async with state.session_factory() as db:
        [due] = [u for u in await retention.due_demo_users(db) if str(u.user_id) == user_id]
    assert not due.has_requests
    assert await retention.apply(state, due) == "deleted"

    with db_engine.connect() as db:
        assert db.scalar(text("SELECT count(*) FROM users WHERE id = :u"), {"u": user_id}) == 0
        assert db.scalar(text("SELECT count(*) FROM threads WHERE id = :t"), {"t": thread}) == 0
        assert (
            db.scalar(text("SELECT count(*) FROM messages WHERE content = :c"), {"c": SECRET}) == 0
        )
    assert _checkpoints(db_engine, thread) == 0
    assert not await _sandbox_exists(backoffice_transport, backoffice_settings, account)


async def test_a_user_with_requests_keeps_the_audit_trail_and_loses_the_conversation(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    db_engine: Engine,
    state: AppState,
) -> None:
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit,
        respond("I can credit $5.00. Shall I go ahead?", "confirmation_request"),
    ]
    async with client_for(settings) as client:
        auth, thread, user_id = await _customer(client)
        await _say(client, auth, thread, SECRET)
    account = _account(db_engine, user_id)
    assert account is not None
    _age(db_engine, user_id)

    async with state.session_factory() as db:
        [due] = [u for u in await retention.due_demo_users(db) if str(u.user_id) == user_id]
    assert due.has_requests
    assert await retention.apply(state, due) == "content_removed"

    with db_engine.connect() as db:
        user = db.execute(
            text("SELECT content_removed_at, backoffice_account_id FROM users WHERE id = :u"),
            {"u": user_id},
        ).one()
        contents = set(
            db.scalars(text("SELECT content FROM messages WHERE thread_id = :t"), {"t": thread})
        )
        arguments = db.scalars(
            text("SELECT arguments FROM action_requests WHERE thread_id = :t"), {"t": thread}
        ).all()
        audit = db.scalars(
            text(
                "SELECT details::text FROM audit_events WHERE action_request_id IN"
                " (SELECT id FROM action_requests WHERE thread_id = :t)"
            ),
            {"t": thread},
        ).all()
    assert user.content_removed_at is not None
    assert user.backoffice_account_id is None
    assert contents == {retention.REMOVED}
    [kept] = arguments
    assert kept["note"] == retention.REMOVED
    assert kept["amount_cents"] == 500  # the record of the request stays
    assert audit  # the trail is complete ...
    assert all("Bob Smith" not in details for details in audit)  # ... and holds no text
    assert _checkpoints(db_engine, thread) == 0
    assert not await _sandbox_exists(backoffice_transport, backoffice_settings, account)
    # Done once: the user is not due again.
    async with state.session_factory() as db:
        assert all(str(u.user_id) != user_id for u in await retention.due_demo_users(db))


async def test_recent_users_and_sessions_are_kept(
    settings: Settings, client_for: ClientFactory, db_engine: Engine, state: AppState
) -> None:
    async with client_for(settings) as client:
        _, _, recent = await _customer(client)
        _, _, expired = await _customer(client)
    with db_engine.begin() as db:
        db.execute(
            text("UPDATE sessions SET expires_at = now() - interval '2 days' WHERE user_id = :u"),
            {"u": expired},
        )

    async with state.session_factory() as db:
        due = {str(u.user_id) for u in await retention.due_demo_users(db)}
        removed = await retention.delete_expired_sessions(db)

    assert recent not in due
    assert expired not in due  # its session expired, but not 7 days ago
    assert removed == 1
    with db_engine.connect() as db:
        users = db.scalar(text("SELECT count(*) FROM sessions WHERE user_id = :u"), {"u": recent})
    assert users == 1


async def test_a_sandbox_no_user_refers_to_is_an_orphan(
    backoffice_database_url: URL, state: AppState, db_engine: Engine
) -> None:
    orphan = await state.sandboxes.provision("billing_question")
    owned = await state.sandboxes.provision("billing_question")
    with db_engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO users (id, role, backoffice_account_id, sandbox_scenario)"
                " VALUES (:id, 'demo_customer', :account, 'billing_question')"
            ),
            {"id": uuid.uuid4(), "account": owned},
        )
    backoffice = create_engine(backoffice_database_url)
    try:
        with backoffice.begin() as db:
            db.execute(
                text(
                    "UPDATE accounts SET created_at = now() - interval '2 days'"
                    " WHERE id IN (:a, :b)"
                ),
                {"a": orphan, "b": owned},
            )
    finally:
        backoffice.dispose()

    orphans = await retention.orphaned_sandboxes(state)

    assert orphan in orphans
    assert owned not in orphans


async def test_the_sweeper_finishes_a_turn_nobody_asked_about(
    settings: Settings, client_for: ClientFactory, db_engine: Engine, state: AppState
) -> None:
    async with client_for(settings) as client:
        _, thread, _ = await _customer(client)
    message, turn = uuid.uuid4(), uuid.uuid4()
    with db_engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :t, 'user', 'Hello', :c)"
            ),
            {"id": message, "t": thread, "c": uuid.uuid4()},
        )
        db.execute(
            text(
                "INSERT INTO agent_turns (id, thread_id, user_message_id, status, lease_owner,"
                " lease_expires_at, attempt) VALUES (:id, :t, :m, 'running', 'dead-process',"
                " now() - interval '5 seconds', 1)"
            ),
            {"id": turn, "t": thread, "m": message},
        )

    await jobs.sweep_turns(state)
    assert state.runner is not None
    for _ in range(100):
        if not state.runner.runs(turn):
            break
        await asyncio.sleep(0.05)

    with db_engine.connect() as db:
        row = db.execute(
            text("SELECT status, attempt FROM agent_turns WHERE id = :id"), {"id": turn}
        ).one()
    assert (row.status, row.attempt) == ("completed", 2)


async def test_the_expiry_job_expires_and_notifies(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    db_engine: Engine,
    state: AppState,
) -> None:
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit,
        respond("I can credit $5.00. Shall I go ahead?", "confirmation_request"),
    ]
    async with client_for(settings) as client:
        auth, thread, _ = await _customer(client)
        await _say(client, auth, thread, "Please credit $5")
    with db_engine.begin() as db:
        db.execute(
            text(
                "UPDATE action_requests SET expires_at = now() - interval '1 minute'"
                " WHERE thread_id = :t"
            ),
            {"t": thread},
        )

    ran = await jobs.with_lock(
        state.session_factory, "expire_action_requests", lambda: jobs.expire_action_requests(state)
    )

    assert ran
    with db_engine.connect() as db:
        status = db.scalar(
            text("SELECT status FROM action_requests WHERE thread_id = :t"), {"t": thread}
        )
        events = db.scalars(
            text("SELECT payload->>'status' FROM outbox_events WHERE payload->>'thread_id' = :t"),
            {"t": thread},
        ).all()
    assert status == "expired"
    assert events == ["expired"]
