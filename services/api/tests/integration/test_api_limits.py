"""Rate limits, token budgets and the spending kill switch, through the API.

Each test has its own Redis key prefix (the `settings` fixture), so counters never
leak between tests or into a developer's running API.
"""

import asyncio
import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_api.turns import LIMIT_REPLY
from northwind_observability.testing import Metrics

pytestmark = pytest.mark.integration

ClientFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]
# Nothing listens on port 1: every Redis command fails at once.
DEAD_REDIS = SecretStr("redis://127.0.0.1:1/0")


async def _session(client: httpx.AsyncClient) -> httpx.Response:
    return await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})


async def _customer(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = await _session(client)
    assert created.status_code == 201, created.text
    auth = {"Authorization": f"Bearer {created.json()['token']}"}
    thread = await client.post("/v1/threads", json={}, headers=auth)
    return auth, thread.json()["id"]


async def _say(
    client: httpx.AsyncClient, auth: dict[str, str], thread_id: str, content: str = "Hello"
) -> httpx.Response:
    return await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": content},
        headers=auth,
    )


def _limited(settings: Settings, **changes: Any) -> Settings:
    return settings.model_copy(update={"rate_limits_enabled": True, **changes})


async def test_demo_sessions_are_limited_per_ip_with_retry_after(
    settings: Settings, client_for: ClientFactory, metrics: Metrics
) -> None:
    limited = _limited(
        settings, rate_limit_demo_sessions_burst=2, rate_limit_demo_sessions_per_hour=6.0
    )
    before = metrics.value("rate_limit.rejections", limit="demo_sessions")
    async with client_for(limited) as client:
        assert (await _session(client)).status_code == 201
        assert (await _session(client)).status_code == 201
        third = await _session(client)

    assert third.status_code == 429
    assert third.json()["error"]["code"] == "rate_limited"
    # One token every 600 seconds: the next one is at most that far away.
    assert 1 <= int(third.headers["Retry-After"]) <= 600
    assert metrics.value("rate_limit.rejections", limit="demo_sessions") == before + 1


async def test_messages_are_limited_per_session_and_a_refused_one_is_not_stored(
    settings: Settings, client_for: ClientFactory, db_engine: Engine
) -> None:
    limited = _limited(settings, rate_limit_messages_burst=2, rate_limit_messages_per_minute=1)
    async with client_for(limited) as client:
        auth, thread_id = await _customer(client)
        assert (await _say(client, auth, thread_id)).status_code == 201
        assert (await _say(client, auth, thread_id)).status_code == 201
        third = await _say(client, auth, thread_id)

    assert third.status_code == 429
    assert 1 <= int(third.headers["Retry-After"]) <= 60
    with db_engine.connect() as db:
        stored = db.scalar(
            text("SELECT count(*) FROM messages WHERE thread_id = :t AND role = 'user'"),
            {"t": thread_id},
        )
    assert stored == 2


async def test_a_used_up_token_budget_stops_the_next_turn(
    settings: Settings, client_for: ClientFactory, chat_model: ScriptedChatModel
) -> None:
    # Reported as a billed model, so its tokens count: at least 20 output per call.
    chat_model.model_name = "gpt-6.1-sol"
    limited = _limited(settings, token_budget_per_session=30)
    async with client_for(limited) as client:
        auth, thread_id = await _customer(client)
        assert (await _say(client, auth, thread_id)).status_code == 201
        refused = await _say(client, auth, thread_id)

    assert refused.status_code == 429
    assert refused.json()["error"]["code"] == "token_budget_exhausted"


async def test_a_budget_that_runs_out_mid_turn_ends_it_with_the_limit_reply(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    metrics: Metrics,
) -> None:
    chat_model.model_name = "gpt-6.1-sol"
    chat_model.steps += [call("get_account_summary", "acc"), respond("Never sent.")]
    limited = _limited(settings, token_budget_per_session=30)
    refused = {"trigger": "message", "outcome": "refused"}
    failed = {"trigger": "message", "outcome": "failed"}
    refused_before = metrics.value("agent.turns", **refused)
    failed_before = metrics.value("agent.turns", **failed)
    async with client_for(limited) as client:
        auth, thread_id = await _customer(client)
        response = await _say(client, auth, thread_id)
        for _ in range(100):  # recorded as the turn's task ends
            if metrics.value("agent.turns", **refused) > refused_before:
                break
            await asyncio.sleep(0.02)

    assert response.status_code == 201
    [reply] = response.json()["replies"]
    assert (reply["kind"], reply["content"]) == ("apology", LIMIT_REPLY)
    # One model call ran; the second was refused before it was made.
    assert len(chat_model.calls) == 1
    # A limit doing its job: refused, not failed, so the success SLO is unaffected.
    assert metrics.value("agent.turns", **refused) == refused_before + 1
    assert metrics.value("agent.turns", **failed) == failed_before


async def test_the_kill_switch_stops_model_calls_at_the_daily_limit(
    settings: Settings,
    client_for: ClientFactory,
    chat_model: ScriptedChatModel,
    metrics: Metrics,
) -> None:
    chat_model.model_name = "gpt-6.1-sol"  # priced, so calls cost something
    capped = settings.model_copy(update={"spend_daily_limit_usd": 0.000001})
    before = metrics.value("kill_switch.rejections", reason="limit")
    async with client_for(capped) as client:
        auth, thread_id = await _customer(client)
        assert (await _say(client, auth, thread_id)).status_code == 201
        stopped = await _say(client, auth, thread_id)

    assert stopped.status_code == 503
    assert stopped.json()["error"]["code"] == "spending_paused"
    assert metrics.value("kill_switch.rejections", reason="limit") == before + 1


async def test_spending_can_be_paused_and_resumed(
    settings: Settings, client_for: ClientFactory
) -> None:
    async with client_for(settings) as client:
        auth, thread_id = await _customer(client)
        app_limits = await _limits(client)
        await app_limits.pause()
        paused = await _say(client, auth, thread_id)
        await app_limits.resume()
        resumed = await _say(client, auth, thread_id)

    assert paused.status_code == 503
    assert resumed.status_code == 201


async def test_the_kill_switch_fails_closed_without_redis_and_rate_limits_fail_open(
    settings: Settings, client_for: ClientFactory, metrics: Metrics, chat_model: ScriptedChatModel
) -> None:
    no_redis = _limited(settings, redis_url=DEAD_REDIS)
    open_before = metrics.value("degraded.events", mode="rate_limit_store_unavailable")
    closed_before = metrics.value("kill_switch.rejections", reason="counter_unavailable")
    async with client_for(no_redis) as client:
        # The session's rate limit cannot be read: let through, and counted.
        auth, thread_id = await _customer(client)
        refused = await _say(client, auth, thread_id)

    assert refused.status_code == 503
    assert refused.json()["error"]["code"] == "spending_paused"
    assert chat_model.calls == []
    assert metrics.value("degraded.events", mode="rate_limit_store_unavailable") > open_before
    assert metrics.value("kill_switch.rejections", reason="counter_unavailable") == (
        closed_before + 1
    )


async def _limits(client: httpx.AsyncClient) -> Any:
    # The app under test, through the ASGI transport the client was built with.
    transport = client._transport
    app = transport.app  # type: ignore[attr-defined]
    return app.state.resources.limits


async def test_scripted_turns_use_up_no_budget_and_no_spending(
    settings: Settings, client_for: ClientFactory, chat_model: ScriptedChatModel, spans: Any
) -> None:
    """The scripted model (tests, demo mode) costs nothing: a budget smaller than one of
    its turns still lets every turn through, and today's spending stays at zero."""
    assert chat_model.model_name == "scripted"
    limited = _limited(settings, token_budget_per_session=30, spend_daily_limit_usd=0.000001)
    async with client_for(limited) as client:
        auth, thread_id = await _customer(client)
        for _ in range(3):
            assert (await _say(client, auth, thread_id)).status_code == 201
        app_limits = await _limits(client)
        _, spent, _ = await app_limits.status()

    assert spent == 0
    # Still recorded, as scripted and not billed.
    chat = next(s for s in spans.all() if s.name.startswith("chat "))
    assert chat.attributes["gen_ai.provider.name"] == "scripted"
    assert chat.attributes["northwind.billable"] is False
    assert chat.attributes["gen_ai.usage.output_tokens"] > 0
