"""Fault injection end to end: the API, the agent and an in-process backoffice whose
requests fail as each test's rules say (latency, errors, hangs, commit-then-fail).

The scripted model plays the agent; everything else is the production code path:
the API's turn runner, the graph, the tools, the backoffice client with its retries,
deadline and circuit breaker, and the backoffice with its idempotency keys.
"""

import asyncio
import json
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_observability.testing import Metrics

pytestmark = pytest.mark.integration

ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _customer(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    assert created.status_code == 201, created.text
    auth = _bearer(created.json()["token"])
    thread = await client.post("/v1/threads", json={}, headers=auth)
    return auth, thread.json()["id"]


async def _say(
    client: httpx.AsyncClient, auth: dict[str, str], thread_id: str, content: str
) -> list[dict[str, Any]]:
    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": content},
        headers=auth,
    )
    assert response.status_code == 201, response.text
    replies: list[dict[str, Any]] = response.json()["replies"]
    return replies


def _tool_result(chat_model: ScriptedChatModel, call_id: str) -> str:
    for model_call in reversed(chat_model.calls):
        for message in model_call.messages:
            if isinstance(message, ToolMessage) and message.tool_call_id == call_id:
                return message.text
    raise AssertionError(f"no result for {call_id}")


def _account_summary_turn(chat_model: ScriptedChatModel, call_id: str) -> None:
    chat_model.steps += [
        call("get_account_summary", call_id),
        respond("Here is what I found.", call_id=f"r-{call_id}"),
    ]


async def test_a_transient_error_is_retried_and_the_customer_never_sees_it(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    faults: Any,
    metrics: Metrics,
) -> None:
    await faults.set("once", target="accounts.get", mode="error", status_code=503, count=1)
    _account_summary_turn(chat_model, "acc")
    before = metrics.value("dependency.retries", dependency="backoffice", reason="5xx")

    async with client_for(settings, faults.transport) as client:
        auth, thread_id = await _customer(client)
        [reply] = await _say(client, auth, thread_id, "What plan am I on?")

    assert reply["kind"] == "answer"
    assert 'status="ok"' in _tool_result(chat_model, "acc")
    assert await faults.fired("once") == 1
    assert metrics.value("dependency.retries", dependency="backoffice", reason="5xx") == (
        before + 1
    )


async def test_latency_below_the_timeout_needs_no_retry(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    faults: Any,
    metrics: Metrics,
) -> None:
    await faults.set("slow", target="accounts.get", mode="latency", latency_ms=300, count=1)
    _account_summary_turn(chat_model, "acc")
    before = metrics.value("dependency.retries", dependency="backoffice")

    async with client_for(settings, faults.transport) as client:
        auth, thread_id = await _customer(client)
        [reply] = await _say(client, auth, thread_id, "What plan am I on?")

    assert reply["kind"] == "answer"
    assert await faults.fired("slow") == 1
    assert metrics.value("dependency.retries", dependency="backoffice") == before


async def test_a_hung_request_is_cut_off_at_its_timeout_and_retried(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    faults: Any,
    metrics: Metrics,
) -> None:
    await faults.set("hang", target="accounts.get", mode="hang", count=1)
    _account_summary_turn(chat_model, "acc")
    before = metrics.value("dependency.retries", dependency="backoffice", reason="timeout")
    quick = settings.model_copy(update={"backoffice_timeout_seconds": 1.0})

    async with client_for(quick, faults.transport) as client:
        auth, thread_id = await _customer(client)
        [reply] = await _say(client, auth, thread_id, "What plan am I on?")

    assert reply["kind"] == "answer"
    assert 'status="ok"' in _tool_result(chat_model, "acc")
    assert metrics.value("dependency.retries", dependency="backoffice", reason="timeout") == (
        before + 1
    )


async def test_an_outage_gives_an_honest_reply_a_handoff_and_then_fails_fast(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    faults: Any,
    metrics: Metrics,
    db_engine: Engine,
) -> None:
    await faults.set("down", target="*", mode="error", status_code=503, rate=1.0)
    for turn in ("a", "b", "c"):
        _account_summary_turn(chat_model, turn)
    degraded_before = metrics.value("degraded.events", mode="backoffice_unavailable")
    rejected_before = metrics.value("circuit_breaker.rejections", dependency="backoffice")

    async with client_for(settings, faults.transport) as client:
        auth, thread_id = await _customer(client)
        [first] = await _say(client, auth, thread_id, "What plan am I on?")
        # Three attempts per call: the second turn's failures open the breaker.
        await _say(client, auth, thread_id, "Are you there?")
        fired = await faults.fired("down")
        await _say(client, auth, thread_id, "Hello?")

    # The model was told the call failed, retried, and that a colleague will follow up.
    result = _tool_result(chat_model, "a")
    assert 'status="unavailable"' in result
    assert "already retried" in result
    assert "case reference" in result
    assert first["kind"] == "answer"
    with db_engine.connect() as db:
        handoffs = db.execute(
            text("SELECT reason, summary FROM handoff_requests WHERE thread_id = :t"),
            {"t": thread_id},
        ).all()
    # One case per turn that met the outage, written by code, not by the model.
    assert len(handoffs) == 3
    assert {h.reason for h in handoffs} == {"unresolved"}
    assert metrics.value("degraded.events", mode="backoffice_unavailable") == (degraded_before + 3)
    # With the breaker open, the third turn's call never reached the backoffice.
    assert await faults.fired("down") == fired
    assert metrics.value("circuit_breaker.rejections", dependency="backoffice") > rejected_before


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
            )
    raise AssertionError("no invoices")


def _confirm(messages: list[BaseMessage]) -> AIMessage:
    for message in reversed(messages):
        if isinstance(message, ToolMessage) and "awaiting_confirmation" in message.text:
            request_id = json.loads(message.text.split("\n")[1])["request_id"]
            return call("confirm_action", "ok", request_id=request_id)
    raise AssertionError("no proposal to confirm")


async def test_commit_then_fail_through_the_agent_gives_exactly_one_credit(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    faults: Any,
    backoffice_settings: BackofficeSettings,
    db_engine: Engine,
    metrics: Metrics,
) -> None:
    """The backoffice commits the credit, then answers 503, as if the response were
    lost. The client retries with the same idempotency key; the backoffice replays
    the stored result. One credit, and the customer is told it was applied."""
    await faults.set(
        "lost-response", target="credits.issue", mode="commit_then_fail", status_code=503, count=1
    )
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit,
        respond("I can credit $5.00. Shall I go ahead?", "confirmation_request"),
        _confirm,
        respond("The $5 credit has been applied.", "action_result"),
    ]
    before = metrics.value("dependency.retries", dependency="backoffice", reason="5xx")

    async with client_for(settings, faults.transport) as client:
        auth, thread_id = await _customer(client)
        [asked] = await _say(client, auth, thread_id, "Please credit $5 for yesterday")
        assert asked["kind"] == "confirmation_request"
        await _say(client, auth, thread_id, "Yes please")
        await _until_no_running_turn(db_engine, thread_id)
        listing = await client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
        me = (await client.get("/v1/me", headers=auth)).json()

    assert await faults.fired("lost-response") == 1
    assert metrics.value("dependency.retries", dependency="backoffice", reason="5xx") == (
        before + 1
    )
    kinds = [m["kind"] for m in listing.json()["items"] if m["role"] == "assistant"]
    assert "action_result" in kinds
    assert "apology" not in kinds
    with db_engine.connect() as db:
        account_id = db.scalar(
            text("SELECT backoffice_account_id FROM users WHERE id = :id"), {"id": me["id"]}
        )
        status = db.scalar(
            text("SELECT status FROM action_requests WHERE thread_id = :t"), {"t": thread_id}
        )
    assert status == "executed"
    # The worker hears about it through the outbox, written in the same transaction.
    with db_engine.connect() as db:
        events = db.execute(
            text(
                "SELECT payload, trace_context FROM outbox_events"
                " WHERE topic = 'customer.notification' AND payload->>'thread_id' = :t"
            ),
            {"t": thread_id},
        ).all()
    assert [e.payload["status"] for e in events] == ["executed"]
    assert "traceparent" in events[0].trace_context
    async with httpx.AsyncClient(transport=faults.transport, base_url="http://bo") as bo:
        credits = await bo.get(
            f"/v1/accounts/{account_id}/credits",
            headers=_bearer(backoffice_settings.agent_token.get_secret_value()),
        )
    assert [c["amount_cents"] for c in credits.json()] == [500]


async def _until_no_running_turn(db_engine: Engine, thread_id: str) -> None:
    for _ in range(200):
        with db_engine.connect() as db:
            running = db.scalar(
                text(
                    "SELECT count(*) FROM agent_turns WHERE thread_id = :t AND status = 'running'"
                ),
                {"t": thread_id},
            )
        if not running:
            return
        await asyncio.sleep(0.05)
    raise AssertionError("a turn is still running")
