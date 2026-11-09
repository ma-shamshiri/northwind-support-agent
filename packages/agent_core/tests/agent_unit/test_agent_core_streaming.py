"""Streaming a turn: reply text from partial `respond` arguments, and tool activity.

The reply text is cut out of JSON that arrives in arbitrary pieces, so the parser is
tested at every possible split point, including inside escape sequences.
"""

import json
from collections.abc import Callable
from typing import Any

import pytest
from langchain_core.messages import AIMessage, AIMessageChunk, message_chunk_to_message
from langgraph.checkpoint.memory import InMemorySaver

from agent_core.context import AgentContext, KnowledgeHit
from agent_core.events import (
    DEFAULT_LABEL,
    TOOL_LABELS,
    ReplyDelta,
    ReplyStream,
    ToolActivity,
    activity,
)
from agent_core.graph import Agent, TurnOutcome
from agent_core.testing import ScriptedChatModel, call, chunked, respond
from agent_core.tools import TOOLS

ContextFactory = Callable[[], AgentContext]

REPLIES = [
    "Your connection drops every evening.",
    'Line one\nLine "two"\tand a backslash \\ here.',
    "Café crème, 50% off — really.",
    "An emoji \U0001f600 and another \U0001f4f6 at the end \U0001f527",
    "",
]


def _arguments(reply: str, *, ensure_ascii: bool, reply_first: bool) -> str:
    fields: dict[str, Any] = {"kind": "answer", "citations": [{"document_id": "a"}]}
    ordered = {"reply": reply, **fields} if reply_first else {**fields, "reply": reply}
    return json.dumps(ordered, ensure_ascii=ensure_ascii)


@pytest.mark.parametrize("reply", REPLIES)
@pytest.mark.parametrize("ensure_ascii", [True, False])
@pytest.mark.parametrize("reply_first", [True, False])
def test_deltas_rebuild_the_reply_at_every_split(
    reply: str, ensure_ascii: bool, reply_first: bool
) -> None:
    arguments = _arguments(reply, ensure_ascii=ensure_ascii, reply_first=reply_first)
    for split in range(len(arguments) + 1):
        stream = ReplyStream()
        text = stream.feed(arguments[:split]) + stream.feed(arguments)
        assert text == reply, split


@pytest.mark.parametrize("reply", REPLIES)
def test_deltas_rebuild_the_reply_one_character_at_a_time(reply: str) -> None:
    arguments = _arguments(reply, ensure_ascii=True, reply_first=True)
    stream = ReplyStream()
    deltas = [stream.feed(arguments[: i + 1]) for i in range(len(arguments))]
    assert "".join(deltas) == reply
    # Every delta is sendable text: no half of a surrogate pair.
    for delta in deltas:
        delta.encode("utf-8")


def test_nothing_is_emitted_before_the_reply_field() -> None:
    stream = ReplyStream()
    assert stream.feed('{"kind": "answer", "citations": [') == ""
    assert stream.feed('{"kind": "answer", "citations": [], "rep') == ""
    assert stream.feed('{"kind": "answer", "citations": [], "reply": "Hi') == "Hi"


def test_text_that_contradicts_what_was_sent_stops_the_stream() -> None:
    stream = ReplyStream()
    assert stream.feed('{"reply": "Hello') == "Hello"
    assert stream.feed('{"reply": "Goodbye"}') == ""
    assert stream.feed('{"reply": "Hello there"}') == ""


def test_every_tool_has_a_customer_safe_label() -> None:
    assert set(TOOL_LABELS) == set(TOOLS)
    for name, label in TOOL_LABELS.items():
        assert "_" not in label
        assert name not in label.lower()
    assert activity("not_a_tool") == ToolActivity(DEFAULT_LABEL)


@pytest.mark.parametrize("size", [1, 3, 50])
def test_chunked_messages_sum_back_to_the_original(size: int) -> None:
    message = AIMessage(
        content="",
        tool_calls=[
            {"name": "search_knowledge", "args": {"query": "café"}, "id": "c1"},
            {"name": "respond", "args": {"reply": "Hi", "kind": "answer"}, "id": "c2"},
        ],
        usage_metadata={"input_tokens": 5, "output_tokens": 2, "total_tokens": 7},
        response_metadata={"model_name": "scripted"},
    )
    chunks = chunked(message, size)
    total: AIMessageChunk = chunks[0]
    for chunk in chunks[1:]:
        total = total + chunk
    rebuilt = message_chunk_to_message(total)
    assert isinstance(rebuilt, AIMessage)
    assert [(c["name"], c["args"], c["id"]) for c in rebuilt.tool_calls] == [
        (c["name"], c["args"], c["id"]) for c in message.tool_calls
    ]
    assert rebuilt.usage_metadata == message.usage_metadata
    assert rebuilt.response_metadata == message.response_metadata


async def _events(
    agent: Agent, ctx: AgentContext, text: str
) -> tuple[list[ToolActivity | ReplyDelta], TurnOutcome]:
    events: list[ToolActivity | ReplyDelta] = []
    async for item in agent.stream(ctx, text):
        if isinstance(item, TurnOutcome):
            return events, item
        events.append(item)
    raise AssertionError("no outcome")


@pytest.mark.parametrize("chunk_size", [1, 7, 1000])
async def test_a_turn_streams_activity_then_reply_text_then_the_outcome(
    offline_context: ContextFactory, knowledge: Any, chunk_size: int
) -> None:
    knowledge.hits = [KnowledgeHit("evening-disconnects", "s", "Title", "Heading", 0.5, "Text")]
    reply = "It drops — every evening.\nLet's check."
    model = ScriptedChatModel(
        steps=[
            call("search_knowledge", "c1", query="evening drops"),
            respond(reply, citations=[{"document_id": "evening-disconnects", "section_slug": "s"}]),
        ],
        chunk_size=chunk_size,
    )
    agent = Agent(model, model_name="scripted", checkpointer=InMemorySaver())

    events, outcome = await _events(agent, offline_context(), "It keeps dropping")

    assert events[0] == ToolActivity("Searching our help articles")
    deltas = events[1:]
    assert all(isinstance(e, ReplyDelta) for e in deltas)
    assert "".join(e.text for e in deltas if isinstance(e, ReplyDelta)) == reply
    assert outcome.reply is not None
    assert outcome.reply["reply"] == reply
    assert len(outcome.reply["citations"]) == 1
    # Usage still arrives through the stream.
    assert outcome.usage["output_tokens"] == 40


async def test_blocked_calls_and_plain_text_emit_no_events(
    offline_context: ContextFactory,
) -> None:
    # A credit above the limit is blocked by the gate and never runs: no activity.
    # A plain-text answer is only known to be the reply at the end: no deltas.
    model = ScriptedChatModel(
        steps=[call("issue_credit", "c1", amount_cents=5000, reason="outage"), AIMessage("Hello.")]
    )
    agent = Agent(model, model_name="scripted", checkpointer=InMemorySaver())
    events, outcome = await _events(agent, offline_context(), "Credit me $50")
    assert events == []
    assert outcome.reply is not None
    assert outcome.reply["reply"] == "Hello."


async def test_an_invalid_reply_still_streamed_its_text(offline_context: ContextFactory) -> None:
    # The text was shown while it arrived; the outcome says the reply is not valid,
    # and the API then replaces the draft with its apology.
    model = ScriptedChatModel(steps=[call("respond", "c1", reply="Hi there", kind="cheerful")])
    agent = Agent(model, model_name="scripted", checkpointer=InMemorySaver())
    events, outcome = await _events(agent, offline_context(), "Hi")
    assert "".join(e.text for e in events if isinstance(e, ReplyDelta)) == "Hi there"
    assert (outcome.stop_reason, outcome.reply) == ("invalid_reply", None)
