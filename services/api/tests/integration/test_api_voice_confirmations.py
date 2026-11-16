"""Spoken confirmations (milestone E, ADR 0009, decision 44), on transcripts.

The scripted model always tries to confirm, as a model misled by the transcript would:
these tests show that code decides what a spoken yes is, and that a read-back the
customer did not hear to the end confirms nothing.
"""

import json
import uuid
from collections.abc import Callable
from typing import Any, Protocol

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, SystemMessage, ToolMessage
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, call, respond

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]


class FakeRooms(Protocol):
    dispatches: list[tuple[str, dict[str, str]]]


Step = Callable[[list[BaseMessage]], AIMessage]


def _result(messages: list[BaseMessage], name: str) -> str:
    return next(m.text for m in reversed(messages) if isinstance(m, ToolMessage) and m.name == name)


def _credit(messages: list[BaseMessage]) -> AIMessage:
    invoice = json.loads(_result(messages, "list_invoices").split("\n")[1])[0]["id"]
    return call(
        "issue_credit",
        "cr",
        invoice_id=invoice,
        amount_cents=500,
        reason_code="service_issue",
        amount_basis="customer_request",
    )


def _confirm(messages: list[BaseMessage]) -> AIMessage:
    waiting = next(
        m.text for m in messages if isinstance(m, ToolMessage) and "awaiting_confirmation" in m.text
    )
    request_id = json.loads(waiting.split("\n")[1])["request_id"]
    return call("confirm_action", "ok", request_id=request_id)


class Call:
    """One customer on a voice call, and the voice worker's view of it."""

    def __init__(self, client: httpx.AsyncClient, auth: dict[str, str], thread: str) -> None:
        self.client, self.auth, self.thread = client, auth, thread
        self.grant: dict[str, str] = {}

    async def start(self, rooms: FakeRooms) -> None:
        started = await self.client.post(
            f"/v1/threads/{self.thread}/voice-calls", headers=self.auth
        )
        assert started.status_code == 201, started.text
        self.grant = {"Authorization": f"Bearer {rooms.dispatches[-1][1]['grant']}"}

    async def say(self, words: str, *, typed: bool = False) -> dict[str, Any]:
        response = await self.client.post(
            f"/v1/threads/{self.thread}/messages",
            json={"client_message_id": str(uuid.uuid4()), "content": words},
            headers=self.auth if typed else self.grant,
        )
        assert response.status_code == 201, response.text
        reply: dict[str, Any] = response.json()["replies"][-1]
        return reply

    async def heard(self, reply: dict[str, Any], spoken: str, *, interrupted: bool) -> None:
        response = await self.client.post(
            f"/v1/threads/{self.thread}/messages/{reply['id']}/spoken",
            json={"spoken": spoken, "interrupted": interrupted},
            headers=self.grant,
        )
        assert response.status_code == 200, response.text


@pytest.fixture
async def on_call(client: httpx.AsyncClient, voice_rooms: FakeRooms) -> Call:
    created = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
    auth = {"Authorization": f"Bearer {created.json()['token']}"}
    thread = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
    caller = Call(client, auth, thread)
    await caller.start(voice_rooms)
    return caller


def _status(db_engine: Engine, thread: str) -> str:
    with db_engine.connect() as db:
        return str(
            db.execute(
                text("SELECT status FROM action_requests WHERE thread_id = :t"), {"t": thread}
            ).scalar_one()
        )


def _propose(model: ScriptedChatModel) -> None:
    model.steps += [
        call("list_invoices", "inv"),
        _credit,
        respond("I can add a credit for the evening drops."),
    ]


async def test_the_read_back_is_written_by_code_in_words(
    on_call: Call, chat_model: ScriptedChatModel
) -> None:
    _propose(chat_model)

    reply = await on_call.say("Could I get a five dollar credit for the drops?")

    assert reply["kind"] == "confirmation_request"
    assert reply["content"].startswith("I can add a credit for the evening drops. To confirm: A")
    assert "five dollars service credit" in reply["content"]
    assert "$" not in reply["content"]
    assert reply["content"].endswith("Please say yes to confirm, or no to cancel.")
    # The voice instruction went to the model with the call's message.
    assert any(
        isinstance(m, SystemMessage) and "voice call" in m.text
        for m in chat_model.calls[0].messages
    )


async def test_a_clear_yes_after_the_whole_read_back_confirms(
    on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    _propose(chat_model)
    proposal = await on_call.say("Could I get a five dollar credit?")
    await on_call.heard(proposal, proposal["content"], interrupted=False)
    chat_model.steps += [_confirm, respond("Done: the credit is on your account.", "action_result")]

    done = await on_call.say("Yes, go ahead.")

    assert done["kind"] == "action_result"
    assert _status(db_engine, on_call.thread) == "executed"


@pytest.mark.parametrize(
    "answer",
    [
        "Uh, maybe.",
        "Yes, but can we make it ten dollars?",
        "Can we do it on Thursday instead?",
        "ok",
    ],
)
async def test_anything_but_a_clear_yes_confirms_nothing(
    answer: str, on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    _propose(chat_model)
    proposal = await on_call.say("Could I get a five dollar credit?")
    await on_call.heard(proposal, proposal["content"], interrupted=False)
    chat_model.steps += [_confirm, respond("Please say yes to confirm, or no to cancel.")]

    await on_call.say(answer)

    assert "only a clear yes confirms" in _result(chat_model.calls[-1].messages, "confirm_action")
    assert _status(db_engine, on_call.thread) == "proposed"


async def test_a_yes_after_an_interrupted_read_back_confirms_nothing(
    on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    _propose(chat_model)
    proposal = await on_call.say("Could I get a five dollar credit?")
    await on_call.heard(
        proposal, "I can add a credit for the evening drops. To confirm:", interrupted=True
    )
    chat_model.steps += [_confirm, respond("Let me read that again.")]

    await on_call.say("Yes.")

    seen = chat_model.calls[-2].messages
    assert "did not hear the whole summary" in _result(
        chat_model.calls[-1].messages, "confirm_action"
    )
    assert _status(db_engine, on_call.thread) == "proposed"
    # The model is told what the customer actually heard.
    assert any(
        isinstance(m, SystemMessage) and 'heard only "I can add a credit' in m.text for m in seen
    )


async def test_a_read_back_never_reported_as_played_counts_as_not_heard(
    on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    _propose(chat_model)
    await on_call.say("Could I get a five dollar credit?")
    chat_model.steps += [_confirm, respond("Let me read that again.")]

    await on_call.say("Yes.")

    assert _status(db_engine, on_call.thread) == "proposed"


async def test_a_spoken_yes_in_the_same_turn_as_the_read_back_confirms_nothing(
    on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit,
        _confirm,  # in the turn that proposed it: the customer has not heard it yet
        respond("I can add a credit."),
    ]

    await on_call.say("Yes.")  # a clear yes, so only the turn rules can stop it

    # Three guards, any one enough: the graph refuses a confirmation that is not the
    # turn's first step, the API one in the proposing turn, and one whose read-back
    # was never stored, so never said.
    assert "Not confirmed" in _result(chat_model.calls[3].messages, "confirm_action")
    assert _status(db_engine, on_call.thread) == "proposed"


async def test_typed_confirmations_keep_the_text_rules(
    on_call: Call, chat_model: ScriptedChatModel, db_engine: Engine
) -> None:
    """Author's decision: the stricter rules are for calls only."""
    chat_model.steps += [
        call("list_invoices", "inv"),
        _credit,
        respond("I can add a $5.00 credit. Shall I?"),
        _confirm,
        respond("Done.", "action_result"),
    ]
    proposal = await on_call.say("Could I get a five dollar credit?", typed=True)
    assert "Please say yes" not in proposal["content"]

    await on_call.say("sure thing", typed=True)

    assert _status(db_engine, on_call.thread) == "executed"
