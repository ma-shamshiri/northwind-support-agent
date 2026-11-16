"""Voice calls (milestone E, ADR 0009): grants, the channel from the credential, and
what the customer heard."""

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

import httpx
import pytest
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, respond
from northwind_api.config import Settings

pytestmark = pytest.mark.integration

# Same types as conftest's; test modules cannot import conftest.
ClientFactory = Callable[[Settings], AbstractAsyncContextManager[httpx.AsyncClient]]


class FakeRooms(Protocol):
    dispatches: list[tuple[str, dict[str, str]]]
    fail: bool


async def _customer(client: httpx.AsyncClient) -> tuple[dict[str, str], str]:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    assert created.status_code == 201, created.text
    auth = {"Authorization": f"Bearer {created.json()['token']}"}
    thread = await client.post("/v1/threads", json={}, headers=auth)
    return auth, thread.json()["id"]


async def _call(
    client: httpx.AsyncClient, auth: dict[str, str], thread: str, rooms: FakeRooms
) -> tuple[dict[str, Any], dict[str, str]]:
    started = await client.post(f"/v1/threads/{thread}/voice-calls", headers=auth)
    assert started.status_code == 201, started.text
    _, metadata = rooms.dispatches[-1]
    return started.json(), {"Authorization": f"Bearer {metadata['grant']}"}


def _say(content: str) -> dict[str, str]:
    return {"client_message_id": str(uuid.uuid4()), "content": content}


async def test_a_call_dispatches_the_worker_with_a_grant_the_browser_never_sees(
    client: httpx.AsyncClient, voice_rooms: FakeRooms
) -> None:
    auth, thread = await _customer(client)

    call, grant = await _call(client, auth, thread, voice_rooms)

    room, metadata = voice_rooms.dispatches[-1]
    assert call["room"] == room
    assert room.startswith(f"voice-{thread}-")
    assert metadata["thread_id"] == thread
    assert call["token"] == f"join:{room}:" + call["token"].split(":", 2)[2]
    secret = grant["Authorization"].removeprefix("Bearer ")
    assert secret not in str(call)
    assert secret != auth["Authorization"].removeprefix("Bearer ")


async def test_spoken_messages_and_their_replies_are_marked_voice(
    client: httpx.AsyncClient,
    voice_rooms: FakeRooms,
    chat_model: ScriptedChatModel,
    db_engine: Engine,
) -> None:
    auth, thread = await _customer(client)
    _, grant = await _call(client, auth, thread, voice_rooms)
    chat_model.steps += [respond("Your plan is Fiber 300."), respond("Typed answer.")]

    spoken = await client.post(
        f"/v1/threads/{thread}/messages", json=_say("My plan?"), headers=grant
    )
    typed = await client.post(
        f"/v1/threads/{thread}/messages", json=_say("And typed?"), headers=auth
    )

    assert spoken.status_code == 201, spoken.text
    assert typed.status_code == 201, typed.text
    with db_engine.connect() as db:
        rows = db.execute(
            text("SELECT role, channel FROM messages WHERE thread_id = :t ORDER BY created_at"),
            {"t": thread},
        ).all()
    assert [tuple(r) for r in rows] == [
        ("user", "voice"),
        ("assistant", "voice"),
        ("user", "text"),
        ("assistant", "text"),
    ]


async def test_the_channel_cannot_be_chosen_by_the_client(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    auth, thread = await _customer(client)

    claimed = await client.post(
        f"/v1/threads/{thread}/messages",
        json=_say("Hello") | {"channel": "voice"},
        headers=auth,
    )

    assert claimed.status_code == 201, claimed.text
    with db_engine.connect() as db:
        channels = db.execute(
            text("SELECT DISTINCT channel FROM messages WHERE thread_id = :t"), {"t": thread}
        ).scalars()
        assert list(channels) == ["text"]  # from the session token, not the body


async def test_a_grant_works_only_on_the_voice_routes_of_its_thread(
    client: httpx.AsyncClient, voice_rooms: FakeRooms
) -> None:
    auth, thread = await _customer(client)
    other = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    _, grant = await _call(client, auth, thread, voice_rooms)
    some_id = uuid.uuid4()

    refused = [
        await client.post(f"/v1/threads/{other}/messages", json=_say("Hi"), headers=grant),
        await client.get(f"/v1/threads/{thread}/messages", headers=grant),
        await client.get("/v1/threads", headers=grant),
        await client.post(f"/v1/threads/{thread}/voice-calls", headers=grant),
        await client.post(f"/v1/threads/{thread}/action-requests/{some_id}/confirm", headers=grant),
        await client.get(f"/v1/threads/{thread}", headers=grant),
        await client.delete("/v1/sessions/current", headers=grant),
    ]

    assert [r.status_code for r in refused] == [403] * len(refused)
    assert {r.json()["error"]["code"] for r in refused} == {"forbidden"}


async def test_spoken_text_must_be_how_the_reply_begins(
    client: httpx.AsyncClient, voice_rooms: FakeRooms, chat_model: ScriptedChatModel
) -> None:
    auth, thread = await _customer(client)
    _, grant = await _call(client, auth, thread, voice_rooms)
    chat_model.steps += [respond("Your plan is Fiber 300. It costs $45.00 a month.")]
    turn = await client.post(f"/v1/threads/{thread}/messages", json=_say("My plan?"), headers=grant)
    reply = turn.json()["replies"][0]["id"]
    url = f"/v1/threads/{thread}/messages/{reply}/spoken"

    heard = await client.post(
        url, json={"spoken": "Your plan is  Fiber 300.", "interrupted": True}, headers=grant
    )
    invented = await client.post(
        url, json={"spoken": "Your plan is free.", "interrupted": True}, headers=grant
    )
    by_customer = await client.post(url, json={"spoken": "Your", "interrupted": True}, headers=auth)

    assert heard.status_code == 200, heard.text
    assert (heard.json()["spoken_content"], heard.json()["interrupted"]) == (
        "Your plan is Fiber 300.",
        True,
    )
    assert invented.status_code == 422
    assert invented.json()["error"]["code"] == "not_spoken_text"
    assert by_customer.status_code == 403


async def test_ending_the_call_or_the_session_ends_the_grant(
    client: httpx.AsyncClient, voice_rooms: FakeRooms
) -> None:
    auth, thread = await _customer(client)
    _, first = await _call(client, auth, thread, voice_rooms)
    _, second = await _call(client, auth, thread, voice_rooms)  # a new call ends the old one

    replaced = await client.post(f"/v1/threads/{thread}/messages", json=_say("Hi"), headers=first)
    ended = await client.delete(f"/v1/threads/{thread}/voice-grant", headers=second)
    after_end = await client.delete(f"/v1/threads/{thread}/voice-grant", headers=second)
    _, third = await _call(client, auth, thread, voice_rooms)
    await client.delete("/v1/sessions/current", headers=auth)
    after_logout = await client.post(
        f"/v1/threads/{thread}/messages", json=_say("Hi"), headers=third
    )

    assert replaced.status_code == 401
    assert ended.status_code == 204
    assert after_end.status_code == 401
    assert after_logout.status_code == 401


async def test_calls_answer_503_without_livekit_or_when_it_fails(
    client: httpx.AsyncClient,
    voice_rooms: FakeRooms,
    client_for: ClientFactory,
    settings: Settings,
) -> None:
    auth, thread = await _customer(client)
    voice_rooms.fail = True
    failed = await client.post(f"/v1/threads/{thread}/voice-calls", headers=auth)
    async with client_for(settings) as unconfigured:
        auth2, thread2 = await _customer(unconfigured)
        missing = await unconfigured.post(f"/v1/threads/{thread2}/voice-calls", headers=auth2)

    assert (failed.status_code, failed.json()["error"]["code"]) == (503, "voice_unavailable")
    assert (missing.status_code, missing.json()["error"]["code"]) == (503, "voice_unavailable")


async def test_another_customers_thread_has_no_calls(
    client: httpx.AsyncClient, voice_rooms: FakeRooms
) -> None:
    _, thread = await _customer(client)
    other_auth, _ = await _customer(client)

    started = await client.post(f"/v1/threads/{thread}/voice-calls", headers=other_auth)

    assert started.status_code == 404
    assert voice_rooms.dispatches == []
