"""Turn event streams: schema and order, resume with Last-Event-ID, the Postgres
fallback, following a running turn, and who may read a stream.

httpx's in-process transport returns a streamed body once it is complete, so these
tests read whole streams; live streaming over a real connection is checked with curl
against uvicorn (docs/development.md).
"""

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage
from redis.asyncio import Redis
from sqlalchemy import Engine, text

from agent_core.context import KnowledgeHit
from agent_core.events import TOOL_LABELS
from agent_core.testing import ScriptedChatModel, call, respond
from agent_core.tools import TOOLS
from northwind_api.config import Settings
from northwind_api.security import hash_password
from northwind_api.turn_events import FALLBACK_ID, TurnEventBuffer, stream_key

pytestmark = pytest.mark.integration

SSE = {"Accept": "text/event-stream"}
REPLY = 'Your connection drops between 19:00 and 23:00 every evening — "every" day.'
CITATION = {"document_id": "evening-disconnects", "section_slug": "check-the-connection-history"}


@dataclass(frozen=True)
class Event:
    id: str
    type: str
    data: dict[str, Any]


def parse(body: str) -> list[Event]:
    """A minimal SSE parser for these tests; comments (pings) are skipped."""
    events: list[Event] = []
    for block in body.split("\n\n"):
        fields: dict[str, str] = {}
        for line in block.splitlines():
            if not line or line.startswith(":"):
                continue
            name, _, value = line.partition(": ")
            fields[name] = value
        if fields:
            events.append(Event(fields["id"], fields["event"], json.loads(fields["data"])))
    return events


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _customer(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post("/v1/sessions/demo", json={"scenario": "evening_disconnects"})
    assert response.status_code == 201, response.text
    return _bearer(response.json()["token"])


async def _operator(client: httpx.AsyncClient, engine: Engine) -> dict[str, str]:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', 'op@example.com', :hash)"
            ),
            {"id": uuid.uuid4(), "hash": hash_password("operator-password-for-tests")},
        )
    response = await client.post(
        "/v1/sessions/operator",
        json={"email": "op@example.com", "password": "operator-password-for-tests"},
    )
    assert response.status_code == 201
    return _bearer(response.json()["token"])


async def _thread(client: httpx.AsyncClient, auth: dict[str, str]) -> str:
    thread_id: str = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    return thread_id


def _body(content: str = "My internet drops every evening", client_id: str | None = None) -> Any:
    return {"client_message_id": client_id or str(uuid.uuid4()), "content": content}


@pytest.fixture
async def redis(settings: Settings) -> AsyncIterator[Redis]:
    client = Redis.from_url(settings.redis_url.get_secret_value())
    yield client
    await client.aclose()


@pytest.fixture
def evening_script(chat_model: ScriptedChatModel, knowledge: Any) -> None:
    knowledge.hits = [
        KnowledgeHit(
            CITATION["document_id"],
            CITATION["section_slug"],
            "Disconnects at the same time every evening",
            "Check the connection history",
            0.71,
            "Look at when the drops happen.",
        )
    ]
    chat_model.steps += [
        call("search_knowledge", "s", query="drops every evening"),
        call("get_device_status", "d", days=14),
        respond(REPLY, citations=[CITATION]),
    ]


async def _streamed_turn(client: httpx.AsyncClient) -> tuple[dict[str, str], str, list[Event]]:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    response = await client.post(
        f"/v1/threads/{thread_id}/messages", json=_body(), headers={**auth, **SSE}
    )
    assert response.status_code == 201, response.text
    assert response.headers["content-type"].startswith("text/event-stream")
    assert response.headers["cache-control"] == "no-cache"
    return auth, thread_id, parse(response.text)


def _deltas(events: list[Event]) -> str:
    return "".join(e.data["text"] for e in events if e.type == "reply.delta")


@pytest.mark.usefixtures("evening_script")
async def test_a_streamed_turn_sends_typed_events_in_order(client: httpx.AsyncClient) -> None:
    _, thread_id, events = await _streamed_turn(client)

    types = [e.type for e in events]
    assert types[0] == "turn.started"
    assert types[1:3] == ["tool.activity", "tool.activity"]
    assert set(types[3:-2]) == {"reply.delta"}
    assert types[-2:] == ["reply.citations", "turn.completed"]
    turn_id = events[0].data["turn_id"]
    assert all(e.data["turn_id"] == turn_id and e.data["attempt"] == 1 for e in events)
    # IDs are Redis stream IDs: unique and increasing.
    ids = [tuple(int(part) for part in e.id.split("-")) for e in events]
    assert ids == sorted(set(ids))

    assert events[0].data["thread_id"] == thread_id
    labels = [e.data["label"] for e in events[1:3]]
    assert labels == [TOOL_LABELS["search_knowledge"], TOOL_LABELS["get_device_status"]]
    for label in labels:
        assert not any(name in label for name in TOOLS)

    completed = events[-1].data
    assert completed["status"] == "completed"
    [reply] = completed["replies"]
    # The streamed text is the stored reply, character for character.
    assert _deltas(events) == reply["content"] == REPLY
    assert reply["kind"] == "answer"
    assert events[-2].data["message_id"] == reply["id"]
    assert events[-2].data["citations"] == reply["citations"]
    assert reply["citations"][0]["document_id"] == CITATION["document_id"]


@pytest.mark.usefixtures("evening_script")
async def test_resuming_with_last_event_id_sends_only_the_missed_events(
    client: httpx.AsyncClient,
) -> None:
    auth, thread_id, events = await _streamed_turn(client)
    turn_id = events[0].data["turn_id"]
    url = f"/v1/threads/{thread_id}/turns/{turn_id}/events"
    deltas = [i for i, e in enumerate(events) if e.type == "reply.delta"]
    for cut in (0, deltas[0], deltas[len(deltas) // 2], len(events) - 2):
        response = await client.get(url, headers={**auth, "Last-Event-ID": events[cut].id})
        assert response.status_code == 200
        resumed = parse(response.text)
        assert resumed == events[cut + 1 :]
        # Received before the cut plus after it: every token exactly once.
        assert _deltas(events[: cut + 1]) + _deltas(resumed) == REPLY

    # Without Last-Event-ID, or with one that is not a stream ID: from the start.
    assert parse((await client.get(url, headers=auth)).text) == events
    garbage = {**auth, "Last-Event-ID": "not-an-id"}
    assert parse((await client.get(url, headers=garbage)).text) == events


@pytest.mark.usefixtures("evening_script")
async def test_without_the_buffer_the_stored_reply_comes_from_postgres(
    client: httpx.AsyncClient, redis: Redis
) -> None:
    auth, thread_id, events = await _streamed_turn(client)
    turn_id = events[0].data["turn_id"]
    url = f"/v1/threads/{thread_id}/turns/{turn_id}/events"
    expected = events[-1].data["replies"]

    # Expired or lost: no buffer at all.
    await redis.delete(stream_key(uuid.UUID(turn_id)))
    [only] = parse((await client.get(url, headers={**auth, "Last-Event-ID": events[3].id})).text)
    assert (only.id, only.type) == (FALLBACK_ID, "turn.completed")
    assert only.data["status"] == "completed"
    assert only.data["replies"] == expected

    # Redis lost its data mid-turn and the runner kept writing: the stream exists
    # but its start is gone, so it cannot be trusted to be complete.
    await redis.xadd(
        stream_key(uuid.UUID(turn_id)),
        {"type": "reply.delta", "data": json.dumps({"turn_id": turn_id, "attempt": 1})},
    )
    [only] = parse((await client.get(url, headers=auth)).text)
    assert (only.id, only.data["replies"]) == (FALLBACK_ID, expected)


async def test_a_running_turn_is_followed_and_never_run_twice(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel, redis: Redis
) -> None:
    release = asyncio.Event()

    async def slow_reply(messages: list[BaseMessage]) -> AIMessage:
        await release.wait()
        return respond("Done.", citations=[])

    chat_model.steps += [call("get_device_status", "d", days=14), slow_reply]
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    body = _body("Check my connection")
    url = f"/v1/threads/{thread_id}/messages"

    async with asyncio.timeout(20):
        first = asyncio.create_task(client.post(url, json=body, headers={**auth, **SSE}))
        turn_id = await _wait_for_event(redis, thread_id, "tool.activity")
        events_url = f"/v1/threads/{thread_id}/turns/{turn_id}/events"
        follower = asyncio.create_task(client.get(events_url, headers=auth))
        # The same message again, streaming: attaches to the running turn.
        attached = asyncio.create_task(client.post(url, json=body, headers={**auth, **SSE}))
        await asyncio.sleep(0.2)

        # The same message without streaming, and another message: both refused,
        # with the running turn's ID so a client can follow it.
        retry = await client.post(url, json=body, headers=auth)
        other = await client.post(url, json=_body("Another question"), headers=auth)
        for refused in (retry, other):
            assert refused.status_code == 409
            error = refused.json()["error"]
            assert error["code"] == "turn_in_progress"
            assert error["details"] == [{"turn_id": turn_id}]

        release.set()
        responses = await asyncio.gather(first, follower, attached)

    assert [r.status_code for r in responses] == [201, 200, 200]
    streams = [parse(r.text) for r in responses]
    assert streams[0] == streams[1] == streams[2]
    assert streams[0][-1].data["replies"][0]["content"] == "Done."
    # One turn: the model was asked for the device status and the reply once each.
    assert len(chat_model.calls) == 2


async def _wait_for_event(redis: Redis, thread_id: str, event_type: str) -> str:
    """The ID of this thread's turn, once its buffer has an event of this type. Other
    tests' buffers may still exist, so the thread is matched from `turn.started`."""
    buffer = TurnEventBuffer(redis, ttl_seconds=600, finished_ttl_seconds=120)
    while True:
        async for key in redis.scan_iter(match="turn-events:*"):
            turn_id = uuid.UUID(key.decode().removeprefix("turn-events:"))
            first = await buffer.first(turn_id)
            if first is None or first.data.get("thread_id") != thread_id:
                continue
            if any(e.type == event_type for e in await buffer.after(turn_id, "0-0")):
                return str(turn_id)
        await asyncio.sleep(0.02)


# --- Who may read a stream ---------------------------------------------------------


@pytest.mark.usefixtures("evening_script")
async def test_only_the_threads_customer_and_operators_can_read_its_events(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    owner, thread_id, events = await _streamed_turn(client)
    turn_id = events[0].data["turn_id"]
    url = f"/v1/threads/{thread_id}/turns/{turn_id}/events"
    stranger = await _customer(client)

    refused = await client.get(url, headers=stranger)
    assert refused.status_code == 404
    assert refused.json()["error"]["code"] == "not_found"
    # Not even with the ID of the last event, and not by naming the stranger's own
    # thread with the owner's turn.
    assert (
        await client.get(url, headers={**stranger, "Last-Event-ID": events[0].id})
    ).status_code == 404
    own_thread = await _thread(client, stranger)
    mixed = f"/v1/threads/{own_thread}/turns/{turn_id}/events"
    assert (await client.get(mixed, headers=stranger)).status_code == 404
    # The owner cannot pair the turn with another of their own threads either.
    owners_other = await _thread(client, owner)
    paired = f"/v1/threads/{owners_other}/turns/{turn_id}/events"
    assert (await client.get(paired, headers=owner)).status_code == 404
    unknown = f"/v1/threads/{thread_id}/turns/{uuid.uuid4()}/events"
    assert (await client.get(unknown, headers=owner)).status_code == 404
    assert (await client.get(url)).status_code == 401

    assert parse((await client.get(url, headers=owner)).text) == events
    operator = await _operator(client, db_engine)
    assert parse((await client.get(url, headers=operator)).text) == events


@pytest.mark.usefixtures("evening_script")
async def test_a_stranger_cannot_attach_by_replaying_a_message(
    client: httpx.AsyncClient, chat_model: ScriptedChatModel
) -> None:
    owner = await _customer(client)
    thread_id = await _thread(client, owner)
    body = _body()
    url = f"/v1/threads/{thread_id}/messages"
    assert (await client.post(url, json=body, headers={**owner, **SSE})).status_code == 201
    calls = len(chat_model.calls)

    stranger = await _customer(client)
    replay = await client.post(url, json=body, headers={**stranger, **SSE})
    assert replay.status_code == 404
    assert replay.json()["error"]["code"] == "not_found"
    assert len(chat_model.calls) == calls


async def test_publishing_without_redis_does_not_fail_the_turn() -> None:

    # Nothing listens on port 1.
    broken = Redis.from_url("redis://127.0.0.1:1/0", socket_connect_timeout=0.2)
    buffer = TurnEventBuffer(broken, ttl_seconds=600, finished_ttl_seconds=120)
    await buffer.publish(uuid.uuid4(), 1, "reply.delta", text="still fine")
    await broken.aclose()
