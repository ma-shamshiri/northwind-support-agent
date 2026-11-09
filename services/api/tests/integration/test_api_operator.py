"""Operator-only routes: the approval queue, a request's record, and decisions."""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.security import hash_session_token, new_session_token
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]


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
            note="Evening drops for a week.",
        )

    return step


@dataclass
class Console:
    client: httpx.AsyncClient
    chat_model: ScriptedChatModel
    db_engine: Engine
    backoffice_transport: httpx.AsyncBaseTransport
    backoffice_settings: BackofficeSettings

    def operator(self, email: str = "op@example.com") -> dict[str, str]:
        """An operator session, created directly (login itself is tested elsewhere)."""
        user_id, token = uuid.uuid4(), new_session_token()
        with self.db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, role, email, password_hash)"
                    " VALUES (:id, 'operator', :email, 'x')"
                ),
                {"id": user_id, "email": email},
            )
            conn.execute(
                text(
                    "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
                    " VALUES (:id, :hash, :user, now() + interval '1 hour')"
                ),
                {"id": uuid.uuid4(), "hash": hash_session_token(token), "user": user_id},
            )
        return {"Authorization": f"Bearer {token}"}

    async def customer(self) -> dict[str, str]:
        session = await self.client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
        return {"Authorization": f"Bearer {session.json()['token']}"}

    async def pending(self, auth: dict[str, str], cents: int = 2500) -> tuple[str, str]:
        """A credit the customer proposed and confirmed with the button; it now waits
        for an operator (above $10). Returns (thread_id, request_id)."""
        thread_id = (await self.client.post("/v1/threads", json={}, headers=auth)).json()["id"]
        self.chat_model.steps += [
            call("list_invoices", "inv"),
            _credit(cents),
            respond("Shall I go ahead?", "confirmation_request"),
        ]
        response = await self.client.post(
            f"/v1/threads/{thread_id}/messages",
            json={"client_message_id": str(uuid.uuid4()), "content": "I want $25 back"},
            headers=auth,
        )
        request_id = response.json()["replies"][0]["action_request_id"]
        confirmed = await self.client.post(
            f"/v1/threads/{thread_id}/action-requests/{request_id}/confirm", headers=auth
        )
        assert confirmed.json()["status"] == "pending_approval"
        return thread_id, request_id

    async def decide(
        self, operator: dict[str, str], request_id: str, decision: str, note: str | None = None
    ) -> httpx.Response:
        return await self.client.post(
            f"/v1/operator/action-requests/{request_id}/decision",
            json={"decision": decision, **({"note": note} if note else {})},
            headers=operator,
        )

    async def settled(self, thread_id: str) -> None:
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

    async def last_message(self, auth: dict[str, str], thread_id: str) -> dict[str, Any]:
        listing = await self.client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
        return dict(listing.json()["items"][-1])


@pytest.fixture
def open_console(
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    chat_model: ScriptedChatModel,
    knowledge: Any,
    db_engine: Engine,
) -> Callable[[Settings], Any]:
    @asynccontextmanager
    async def open_(settings: Settings) -> AsyncIterator[Console]:
        app = create_app(
            settings,
            backoffice_transport=backoffice_transport,
            chat_model=chat_model,
            knowledge=knowledge,
        )
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                yield Console(
                    client, chat_model, db_engine, backoffice_transport, backoffice_settings
                )

    return open_


@pytest.fixture
async def console(
    settings: Settings, open_console: Callable[[Settings], Any]
) -> AsyncIterator[Console]:
    async with open_console(settings) as opened:
        yield opened


# --- Who may use the console ----------------------------------------------------------


async def test_customer_tokens_get_403_on_every_operator_route(console: Console) -> None:
    auth = await console.customer()
    _, request_id = await console.pending(auth)
    base = "/v1/operator/action-requests"
    responses = [
        await console.client.get(base, headers=auth),
        await console.client.get(f"{base}/{request_id}", headers=auth),
        await console.decide(auth, request_id, "approve"),
    ]
    assert [r.status_code for r in responses] == [403, 403, 403]
    assert {r.json()["error"]["code"] for r in responses} == {"forbidden"}
    assert (await console.client.get(base)).status_code == 401
    assert await console.credits(auth) == []


async def test_an_operator_cannot_decide_a_request_the_customer_has_not_confirmed(
    console: Console,
) -> None:
    auth = await console.customer()
    thread_id = (await console.client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    console.chat_model.steps += [
        call("list_invoices", "inv"),
        _credit(2500),
        respond("Shall I go ahead?", "confirmation_request"),
    ]
    response = await console.client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": "$25 please"},
        headers=auth,
    )
    request_id = response.json()["replies"][0]["action_request_id"]
    refused = await console.decide(console.operator(), request_id, "approve")
    assert refused.status_code == 409
    assert refused.json()["error"]["code"] == "action_request_conflict"
    assert await console.credits(auth) == []


# --- The queue and the record ---------------------------------------------------------


async def test_the_queue_lists_waiting_requests_newest_first(console: Console) -> None:
    auth = await console.customer()
    _, first = await console.pending(auth, 2500)
    _, second = await console.pending(await console.customer(), 1500)
    queue = await console.client.get("/v1/operator/action-requests", headers=console.operator())
    items = queue.json()["items"]
    assert [i["id"] for i in items] == [second, first]
    assert items[0]["rule"] == "credit_above_threshold"
    assert items[0]["credit_cents"] == 1500
    assert 0 <= items[0]["age_seconds"] < 60
    assert 86_000 < items[0]["expires_in_seconds"] <= 86_400
    # Written for the operator, with the account holder's name (billing_question).
    assert items[0]["customer_name"] == "Elena Fischer"
    assert items[0]["operator_summary"].startswith(
        "$15.00 service credit for Elena Fischer on the invoice for"
    )
    assert "your" not in items[0]["operator_summary"]


async def test_the_record_shows_the_action_the_reason_the_conversation_and_the_audit(
    console: Console,
) -> None:
    auth = await console.customer()
    thread_id, request_id = await console.pending(auth)
    detail = await console.client.get(
        f"/v1/operator/action-requests/{request_id}", headers=console.operator()
    )
    assert detail.status_code == 200
    body = detail.json()
    assert body["summary"].startswith("A $25.00 service credit on your invoice for")
    assert body["arguments"]["amount_cents"] == 2500
    assert body["arguments"]["note"] == "Evening drops for a week."
    assert body["agent_note"] == "Evening drops for a week."
    # What the agent had read, copied from the checkpoint: the note can be checked
    # against it.
    assert [e["tool"] for e in body["evidence"]] == ["list_invoices"]
    assert '"Fiber 300 monthly service"' in body["evidence"][0]["result"]
    assert body["policy"]["rule"] == "credit_above_threshold"
    assert (body["policy"]["issued_cents"], body["policy"]["window_days"]) == (0, 7)
    assert [m["role"] for m in body["messages"]][:2] == ["user", "assistant"]
    kinds = [(e["kind"], e["name"]) for e in body["trace"]]
    assert kinds[:4] == [
        ("customer", None),
        ("tool_call", "list_invoices"),
        ("tool_result", "list_invoices"),
        ("tool_call", "issue_credit"),
    ]
    proposal = next(
        e for e in body["trace"] if e["kind"] == "tool_result" and e["name"] == "issue_credit"
    )
    assert proposal["status"] == "awaiting_confirmation"
    assert [(e["event"], e["actor_type"]) for e in body["audit"]] == [
        ("proposed", "agent"),
        ("confirmed", "customer"),
        ("approval_requested", "system"),
    ]
    assert body["audit"][1]["details"] == {"by": "button"}
    # Customers see the thread, never the operator view.
    assert (await console.client.get(f"/v1/threads/{thread_id}", headers=auth)).status_code == 200


# --- Decisions ------------------------------------------------------------------------


async def test_an_approved_request_runs_once_and_the_customer_sees_it(console: Console) -> None:
    auth = await console.customer()
    thread_id, request_id = await console.pending(auth)
    operator = console.operator()
    approved = await console.decide(operator, request_id, "approve", "Repeated drops confirmed.")
    assert (approved.status_code, approved.json()["status"]) == (200, "approved")
    await console.settled(thread_id)
    assert await console.credits(auth) == [2500]
    last = await console.last_message(auth, thread_id)
    assert (last["kind"], last["action_request_id"]) == ("action_result", request_id)
    assert last["content"].startswith("All set: a $25.00 service credit on your invoice for")
    again = await console.decide(operator, request_id, "approve")
    assert again.status_code == 409
    await console.settled(thread_id)
    assert await console.credits(auth) == [2500]
    detail = await console.client.get(
        f"/v1/operator/action-requests/{request_id}", headers=operator
    )
    audit = [(e["event"], e["actor"]) for e in detail.json()["audit"]]
    assert audit[-2:] == [("approved", "op@example.com"), ("executed", None)]
    assert detail.json()["decided_by"] == "op@example.com"


async def test_a_rejection_is_explained_to_the_customer(console: Console) -> None:
    auth = await console.customer()
    thread_id, request_id = await console.pending(auth)
    note = "The outage was already credited last week."
    rejected = await console.decide(console.operator(), request_id, "reject", note)
    assert rejected.json()["status"] == "rejected"
    last = await console.last_message(auth, thread_id)
    assert last["kind"] == "action_result"
    assert last["content"].startswith(
        "A colleague reviewed this request and did not approve it, so nothing was changed"
    )
    assert last["content"].endswith(f"Their note: {note}")
    assert await console.credits(auth) == []


async def test_of_two_operators_deciding_at_once_exactly_one_wins(console: Console) -> None:
    auth = await console.customer()
    thread_id, request_id = await console.pending(auth)
    one, two = console.operator("one@example.com"), console.operator("two@example.com")
    results = await asyncio.gather(
        console.decide(one, request_id, "approve"),
        console.decide(two, request_id, "reject", "No."),
    )
    assert sorted(r.status_code for r in results) == [200, 409]
    await console.settled(thread_id)
    winner = next(r for r in results if r.status_code == 200).json()["status"]
    assert await console.credits(auth) == ([2500] if winner == "approved" else [])


async def test_an_expired_request_cannot_be_approved(console: Console, db_engine: Engine) -> None:
    auth = await console.customer()
    thread_id, request_id = await console.pending(auth)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE action_requests SET expires_at = now() - interval '1 second'"))
    refused = await console.decide(console.operator(), request_id, "approve")
    assert refused.status_code == 409
    last = await console.last_message(auth, thread_id)
    assert "could not review this request in time" in last["content"]
    assert await console.credits(auth) == []


async def test_a_request_waiting_for_approval_survives_a_restart(
    settings: Settings, open_console: Callable[[Settings], Any]
) -> None:
    """The process that held the conversation stops while the request waits; a new
    one approves it, and the action runs exactly once."""
    async with open_console(settings) as before:
        auth = await before.customer()
        thread_id, request_id = await before.pending(auth)
    async with open_console(settings) as after:
        approved = await after.decide(after.operator(), request_id, "approve")
        assert approved.status_code == 200
        await after.settled(thread_id)
        assert await after.credits(auth) == [2500]
        assert (await after.last_message(auth, thread_id))["content"].startswith("All set:")
