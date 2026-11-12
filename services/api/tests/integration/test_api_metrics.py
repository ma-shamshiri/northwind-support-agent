"""Metrics recorded by a customer turn, and the stream reader's fallback counted."""

import asyncio
import uuid
from collections.abc import Callable

import httpx
import pytest
from redis.asyncio import Redis

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_observability.testing import Metrics

pytestmark = pytest.mark.integration

SSE = {"Accept": "text/event-stream"}


async def _session(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    assert created.status_code == 201, created.text
    auth = {"Authorization": f"Bearer {created.json()['token']}"}
    thread = await client.post("/v1/threads", json={}, headers=auth)
    return auth, thread.json()["id"]


async def _until(check: Callable[[], bool], seconds: float = 2.0) -> None:
    # Turn metrics are recorded as the turn's task ends, just after its last event.
    for _ in range(int(seconds / 0.02)):
        if check():
            return
        await asyncio.sleep(0.02)


async def test_a_turn_records_outcome_latency_tokens_and_cost(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, metrics: Metrics
) -> None:
    chat_model.model_name = "gpt-6.1-sol"
    chat_model.steps += [
        call("get_account_summary", "acc"),
        respond("Your account is active.", call_id="r1"),
    ]
    auth, thread_id = await _session(client)
    labels = {"trigger": "message", "outcome": "completed"}
    turns_before = metrics.value("agent.turns", **labels)
    ttft_before = metrics.count("agent.time_to_first_token", trigger="message")
    calls_before = metrics.value("agent.model.calls", model="gpt-6.1-sol", outcome="ok")
    tools_before = metrics.value("agent.tool.calls", tool="get_account_summary", status="ok")
    cost_before = metrics.value("agent.model.cost_usd", model="gpt-6.1-sol")

    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": "Is my account active?"},
        headers=auth,
    )

    assert response.status_code == 201, response.text
    await _until(lambda: metrics.value("agent.turns", **labels) > turns_before)
    assert metrics.value("agent.turns", **labels) == turns_before + 1
    assert metrics.count("agent.turn.duration", **labels) >= 1
    assert metrics.count("agent.time_to_first_token", trigger="message") == ttft_before + 1
    assert metrics.value("agent.model.calls", model="gpt-6.1-sol", outcome="ok") == (
        calls_before + 2
    )
    assert metrics.value("agent.tool.calls", tool="get_account_summary", status="ok") == (
        tools_before + 1
    )
    assert metrics.value("agent.model.cost_usd", model="gpt-6.1-sol") > cost_before
    assert metrics.value("agent.model.tokens", model="gpt-6.1-sol", type="output") > 0


async def test_reading_a_turn_without_its_buffer_counts_the_fallback(
    client: httpx.AsyncClient, settings: Settings, metrics: Metrics
) -> None:
    auth, thread_id = await _session(client)
    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": "Hello"},
        headers=auth,
    )
    turn_id = response.json()["turn_id"]
    redis = Redis.from_url(settings.redis_url.get_secret_value())
    try:
        # As if Redis had restarted and lost the buffer.
        await redis.delete(f"turn-events:{turn_id}")
    finally:
        await redis.aclose()
    before = metrics.value("degraded.events", mode="stream_postgres_fallback")

    events = await client.get(f"/v1/threads/{thread_id}/turns/{turn_id}/events", headers=auth | SSE)

    assert "turn.completed" in events.text
    assert metrics.value("degraded.events", mode="stream_postgres_fallback") == before + 1
