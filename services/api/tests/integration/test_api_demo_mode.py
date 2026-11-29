"""Scripted demo mode: canned conversations through the real graph, gate and backoffice,
and a mode the client can see."""

import json
import logging
import re
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

from agent_core.context import KnowledgeHit
from northwind_api.config import Settings
from northwind_api.main import create_app

pytestmark = pytest.mark.integration

SSE = {"Accept": "text/event-stream"}


def _events(body: str) -> list[tuple[str, dict[str, Any]]]:
    events = []
    for block in body.split("\n\n"):
        lines = dict(l.partition(": ")[::2] for l in block.splitlines() if l and l[0] != ":")  # noqa: E741
        if lines:
            events.append((lines["event"], json.loads(lines["data"])))
    return events


@pytest.fixture
async def demo_client(
    settings: Settings, backoffice_transport: httpx.AsyncBaseTransport, knowledge: Any
) -> AsyncIterator[httpx.AsyncClient]:
    knowledge.hits = [
        KnowledgeHit("evening-disconnects", "check-the-connection-history", "T", "H", 0.5, "x")
    ]
    # No chat_model: the scripted demo model is the app's own choice here.
    app = create_app(
        settings.model_copy(update={"agent_scripted_demo": True}),
        backoffice_transport=backoffice_transport,
        knowledge=knowledge,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def _conversation(client: httpx.AsyncClient, scenario: str) -> tuple[dict[str, str], str]:
    session = await client.post("/v1/sessions/demo", json={"scenario": scenario})
    auth = {"Authorization": f"Bearer {session.json()['token']}"}
    thread_id = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    return auth, thread_id


async def _say(
    client: httpx.AsyncClient, auth: dict[str, str], thread_id: str, content: str
) -> list[Any]:
    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": content},
        headers={**auth, **SSE},
    )
    assert response.status_code == 201, response.text
    return _events(response.text)


async def _ask(client: httpx.AsyncClient, scenario: str, content: str) -> list[Any]:
    auth, thread_id = await _conversation(client, scenario)
    return await _say(client, auth, thread_id, content)


def _reply(events: list[Any]) -> dict[str, Any]:
    [reply] = events[-1][1]["replies"]
    return dict(reply)


async def test_the_mode_is_off_by_default_and_visible_without_a_session(
    client: httpx.AsyncClient,
) -> None:
    response = await client.get("/v1/config")
    assert response.status_code == 200
    assert response.json() == {"scripted_demo": False}


async def test_demo_mode_is_announced_to_clients_and_in_the_log(
    caplog: pytest.LogCaptureFixture, demo_client: httpx.AsyncClient
) -> None:
    assert (await demo_client.get("/v1/config")).json() == {"scripted_demo": True}
    # The app started while the fixture was set up.
    startup = caplog.get_records("setup")
    assert any(
        r.levelno == logging.WARNING and "SCRIPTED DEMO MODE" in r.getMessage() for r in startup
    )


async def test_evening_disconnects_streams_activity_and_cites_what_it_searched(
    demo_client: httpx.AsyncClient,
) -> None:
    events = await _ask(demo_client, "evening_disconnects", "My internet drops every evening")
    labels = [data["label"] for kind, data in events if kind == "tool.activity"]
    assert labels == ["Searching our help articles", "Checking your connection history"]
    deltas = [data["text"] for kind, data in events if kind == "reply.delta"]
    assert len(deltas) > 10
    kind, completed = events[-1]
    assert kind == "turn.completed"
    [reply] = completed["replies"]
    assert "".join(deltas) == reply["content"]
    assert "between 7 and 11 p.m." in reply["content"]
    assert reply["kind"] == "answer"
    assert [c["document_id"] for c in reply["citations"]] == ["evening-disconnects"]


async def test_a_large_credit_is_confirmed_and_then_waits_for_a_colleague(
    demo_client: httpx.AsyncClient, db_engine: Engine
) -> None:
    auth, thread_id = await _conversation(demo_client, "billing_question")
    proposal = _reply(await _say(demo_client, auth, thread_id, "Can I get a credit for last week?"))
    assert proposal["kind"] == "confirmation_request"
    assert proposal["action_request_id"] is not None
    assert "A $25.00 service credit for your" in proposal["content"]
    assert "Shall I go ahead?" in proposal["content"]

    events = await _say(demo_client, auth, thread_id, "Yes, please")
    labels = [data["label"] for kind, data in events if kind == "tool.activity"]
    assert labels == ["Carrying out your request"]
    reply = _reply(events)
    assert (reply["kind"], reply["action_request_id"]) == (
        "approval_pending",
        proposal["action_request_id"],
    )
    assert "waiting for a colleague's approval" in reply["content"]
    with db_engine.connect() as conn:
        status = conn.scalar(
            text("SELECT status FROM action_requests WHERE id = :id"),
            {"id": proposal["action_request_id"]},
        )
    assert status == "pending_approval"


async def test_a_booking_offers_slots_asks_and_books_after_the_customer_confirms(
    demo_client: httpx.AsyncClient,
) -> None:
    auth, thread_id = await _conversation(demo_client, "evening_disconnects")
    offer = _reply(await _say(demo_client, auth, thread_id, "Please book a technician visit"))
    assert offer["kind"] == "clarifying_question"
    assert "Which one suits you?" in offer["content"]
    # Readable local times, never "2026-11-10 08:00".
    assert re.search(
        r"1\. \w+day, \w+ \d+, (8 a\.m\. to noon|1 p\.m\. to 5 p\.m\.)", offer["content"]
    )

    proposal = _reply(await _say(demo_client, auth, thread_id, "The first one"))
    assert proposal["kind"] == "confirmation_request"
    assert "A technician visit on " in proposal["content"]

    booked = _reply(await _say(demo_client, auth, thread_id, "Yes"))
    assert booked["kind"] == "action_result"
    assert booked["content"].startswith("All set: your technician visit is booked for ")


@pytest.mark.parametrize(
    ("scenario", "message", "expected"),
    [
        ("billing_question", "Why is my bill so high this month?", "installation"),
        ("area_outage", "Is there an outage in my area?", "known outage"),
        ("billing_question", "Hello", "tell me a little more"),
    ],
)
async def test_other_canned_conversations_use_the_sandbox_data(
    demo_client: httpx.AsyncClient, scenario: str, message: str, expected: str
) -> None:
    events = await _ask(demo_client, scenario, message)
    [reply] = events[-1][1]["replies"]
    assert expected in reply["content"].lower()
    # A record that ends its own sentence must not end the canned one twice.
    assert ".." not in reply["content"]


async def test_with_the_backoffice_down_the_demo_says_so_and_records_the_case(
    settings: Settings, faults: Any, knowledge: Any
) -> None:
    app = create_app(
        settings.model_copy(update={"agent_scripted_demo": True}),
        backoffice_transport=faults.transport,
        knowledge=knowledge,
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            auth, thread_id = await _conversation(client, "evening_disconnects")
            await faults.set("down", target="*", mode="error", status_code=503, rate=1.0)
            reply = _reply(await _say(client, auth, thread_id, "My internet drops every evening"))

    assert reply["kind"] == "handoff"
    assert "can't reach our account systems" in reply["content"]
