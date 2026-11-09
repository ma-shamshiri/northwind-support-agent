"""Scripted demo mode: canned conversations through the real graph, gate and backoffice,
and a mode the client can see."""

import json
import logging
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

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


async def _ask(client: httpx.AsyncClient, scenario: str, content: str) -> list[Any]:
    session = await client.post("/v1/sessions/demo", json={"scenario": scenario})
    auth = {"Authorization": f"Bearer {session.json()['token']}"}
    thread_id = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    response = await client.post(
        f"/v1/threads/{thread_id}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": content},
        headers={**auth, **SSE},
    )
    assert response.status_code == 201, response.text
    return _events(response.text)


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
    assert "19:00 and 23:00" in reply["content"]
    assert reply["kind"] == "answer"
    assert [c["document_id"] for c in reply["citations"]] == ["evening-disconnects"]


async def test_a_large_credit_is_held_for_a_colleague(demo_client: httpx.AsyncClient) -> None:
    events = await _ask(demo_client, "billing_question", "Can I get a credit for last week?")
    labels = [data["label"] for kind, data in events if kind == "tool.activity"]
    # The policy gate held the $25 credit: it never ran, so it shows no activity.
    assert "Applying a credit to your account" not in labels
    [reply] = events[-1][1]["replies"]
    assert reply["kind"] == "approval_pending"
    assert "colleague" in reply["content"]


@pytest.mark.parametrize(
    ("scenario", "message", "expected"),
    [
        ("billing_question", "Why is my bill so high this month?", "installation"),
        ("area_outage", "Is there an outage in my area?", "known outage"),
        ("evening_disconnects", "Please book a technician visit", "booked a technician visit"),
        ("billing_question", "Hello", "tell me a little more"),
    ],
)
async def test_other_canned_conversations_use_the_sandbox_data(
    demo_client: httpx.AsyncClient, scenario: str, message: str, expected: str
) -> None:
    events = await _ask(demo_client, scenario, message)
    [reply] = events[-1][1]["replies"]
    assert expected in reply["content"].lower()
