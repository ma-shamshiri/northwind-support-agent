"""One customer turn is one trace across the API, the agent and the backoffice."""

import asyncio
import json
import logging
import uuid
from decimal import Decimal

import httpx
import pytest
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.trace import SpanKind
from sqlalchemy import Engine, text

from agent_core import pricing
from agent_core.testing import ScriptedChatModel, call, respond
from northwind_observability.logs import JsonFormatter
from northwind_observability.testing import Spans

pytestmark = pytest.mark.integration

SECRET_WORDS = "my cat Whiskers ate the router cable"


async def _session(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    assert created.status_code == 201, created.text
    auth = {"Authorization": f"Bearer {created.json()['token']}"}
    thread = await client.post("/v1/threads", json={}, headers=auth)
    return auth, thread.json()["id"]


def _in_trace(spans: Spans, root: ReadableSpan) -> list[ReadableSpan]:
    assert root.context is not None
    return [s for s in spans.all() if s.context and s.context.trace_id == root.context.trace_id]


async def test_one_turn_is_one_trace_with_tokens_and_cost(
    client: httpx.AsyncClient,
    chat_model: ScriptedChatModel,
    spans: Spans,
    db_engine: Engine,
) -> None:
    chat_model.model_name = "gpt-6.1-sol"
    chat_model.cached_input_tokens = 40
    chat_model.reasoning_tokens = 6
    chat_model.steps += [
        call("get_account_summary", "acc"),
        respond("Your account is active.", call_id="r1"),
    ]
    auth, thread_id = await _session(client)
    spans.clear()

    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": SECRET_WORDS},
        headers=auth,
    )

    assert response.status_code == 201, response.text
    request = spans.one("POST /v1/threads/{thread_id}/messages")
    trace = _in_trace(spans, request)
    names = [s.name for s in trace]
    turn = spans.one("agent.turn")
    assert turn in trace
    assert turn.parent is not None
    assert request.context is not None
    assert turn.parent.span_id == request.context.span_id
    for node in ("prepare", "agent", "policy_gate", "tools", "finalize"):
        assert f"node {node}" in names
    assert names.count("chat gpt-6.1-sol") == 2
    tool = spans.one("execute_tool get_account_summary")
    assert tool in trace
    assert tool.attributes is not None
    assert tool.attributes["northwind.tool.status"] == "ok"
    # The backoffice call: the API's client span, and the backoffice's server span
    # continuing the same trace from the traceparent header.
    client_span = next(s for s in trace if s.kind == SpanKind.CLIENT and s.name.startswith("GET"))
    server_span = next(s for s in trace if s.kind == SpanKind.SERVER and "/v1/accounts/" in s.name)
    assert server_span.parent is not None
    assert client_span.context is not None
    assert server_span.parent.span_id == client_span.context.span_id
    # Database calls, through the psycopg instrumentation.
    assert any(
        s.instrumentation_scope is not None
        and s.instrumentation_scope.name == "opentelemetry.instrumentation.psycopg"
        for s in trace
    )

    chats = [s for s in trace if s.name == "chat gpt-6.1-sol"]
    expected_cost = 0.0
    for chat in chats:
        attributes = chat.attributes
        assert attributes is not None
        assert attributes["gen_ai.provider.name"] == "openai"
        assert attributes["gen_ai.usage.cache_read.input_tokens"] == 40
        tokens = (
            int(str(attributes["gen_ai.usage.input_tokens"])),
            40,
            int(str(attributes["gen_ai.usage.output_tokens"])),
        )
        cost = pricing.call_cost("gpt-6.1-sol", *tokens)
        assert attributes["northwind.cost_usd"] == pytest.approx(cost)
        expected_cost += cost
        assert attributes["gen_ai.usage.reasoning.output_tokens"] == 6
        assert chat.events[0].name == "first_output"
    # Which step each call chose, and where the reply started (the latency breakdown).
    chats.sort(key=lambda span: span.start_time or 0)
    assert [c.attributes["northwind.response.tool_calls"] for c in chats if c.attributes] == [
        ("get_account_summary",),
        ("respond",),
    ]
    assert [e.name for e in chats[0].events] == ["first_output"]
    assert [e.name for e in chats[1].events] == ["first_output", "reply_started"]
    assert turn.attributes is not None
    first_text = turn.attributes["northwind.turn.time_to_first_text_ms"]
    assert isinstance(first_text, int)
    assert first_text >= 0

    # The stored reply carries the same totals.
    with db_engine.connect() as db:
        row = db.execute(
            text(
                "SELECT cached_input_tokens, cost_usd FROM messages"
                " WHERE thread_id = :thread AND role = 'assistant'"
            ),
            {"thread": thread_id},
        ).one()
        stored_context = db.execute(
            text("SELECT trace_context FROM agent_turns WHERE thread_id = :thread"),
            {"thread": thread_id},
        ).scalar_one()
    assert row.cached_input_tokens == 80
    assert row.cost_usd == Decimal(f"{expected_cost:.6f}")
    assert request.context is not None
    assert format(request.context.trace_id, "032x") in stored_context["traceparent"]

    # No span carries the customer's words.
    for span in spans.all():
        for value in (span.attributes or {}).values():
            assert "Whiskers" not in str(value)


async def test_a_takeover_joins_the_trace_of_the_turn(
    client: httpx.AsyncClient, spans: Spans, db_engine: Engine
) -> None:
    """A turn whose process died is finished by another request; its attempt joins the
    trace of the request that created the turn, and links the request that took over."""
    auth, thread_id = await _session(client)
    original_trace = "4bf92f3577b34da6a3ce929d0e0e4736"
    message_id, turn_id = uuid.uuid4(), uuid.uuid4()
    with db_engine.begin() as db:
        db.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :thread, 'user', 'Hello', :client)"
            ),
            {"id": message_id, "thread": thread_id, "client": uuid.uuid4()},
        )
        db.execute(
            text(
                "INSERT INTO agent_turns (id, thread_id, user_message_id, status, lease_owner,"
                " lease_expires_at, attempt, trace_context) VALUES (:id, :thread, :message,"
                " 'running', 'dead-process', now() - interval '5 seconds', 1, :context)"
            ),
            {
                "id": turn_id,
                "thread": thread_id,
                "message": message_id,
                "context": json.dumps({"traceparent": f"00-{original_trace}-00f067aa0ba902b7-01"}),
            },
        )
    spans.clear()

    events = await client.get(f"/v1/threads/{thread_id}/turns/{turn_id}/events", headers=auth)

    assert events.status_code == 200
    # The stream ends with the turn's last event, just before its task (and span) ends.
    for _ in range(100):
        if spans.named("agent.turn"):
            break
        await asyncio.sleep(0.02)
    turn = spans.one("agent.turn")
    assert turn.context is not None
    assert format(turn.context.trace_id, "032x") == original_trace
    assert turn.attributes is not None
    assert turn.attributes["northwind.turn.attempt"] == 2
    request = spans.one("GET /v1/threads/{thread_id}/turns/{turn_id}/events")
    assert request.context is not None
    assert [link.context.span_id for link in turn.links] == [request.context.span_id]


async def test_a_turn_logs_neither_the_customer_text_nor_the_token(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, caplog: pytest.LogCaptureFixture
) -> None:
    chat_model.steps += [call("get_account_summary", "acc"), respond("Done.", call_id="r1")]
    auth, thread_id = await _session(client)
    token = auth["Authorization"].removeprefix("Bearer ")
    caplog.set_level(logging.DEBUG)

    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": SECRET_WORDS},
        headers=auth,
    )

    assert response.status_code == 201
    formatter = JsonFormatter("northwind-api")
    lines = [formatter.format(record) for record in caplog.records]
    assert lines
    for line in lines:
        assert "Whiskers" not in line
        assert token not in line
