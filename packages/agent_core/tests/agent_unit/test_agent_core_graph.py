"""Graph behaviour with the scripted model, an in-memory checkpointer and no backoffice.

Covers routing, the iteration limit, the three ways a turn can end (answer, clarifying
question, "I don't know"), citation filtering, history across turns, and arguments the
model must not be able to use. Paths that need business data run against the real
backoffice in agent_integration.
"""

from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent_core.context import AgentContext, KnowledgeHit
from agent_core.graph import PROMPT_VERSION, SYSTEM_PROMPT, Agent, AgentLimits
from agent_core.testing import ScriptedChatModel, call, respond

ContextFactory = Callable[[], AgentContext]


def _hit(document_id: str, section_slug: str, text: str = "Relevant text.") -> KnowledgeHit:
    return KnowledgeHit(document_id, section_slug, "Title", "Heading", 0.5, text)


def _agent(steps: list[Any], limits: AgentLimits | None = None) -> tuple[Agent, ScriptedChatModel]:
    model = ScriptedChatModel(steps=steps)
    return Agent(model, model_name="scripted", checkpointer=InMemorySaver(), limits=limits), model


def _tool_results(messages: list[BaseMessage]) -> list[ToolMessage]:
    return [m for m in messages if isinstance(m, ToolMessage)]


async def _messages(agent: Agent, ctx: AgentContext) -> list[BaseMessage]:
    state = await agent.graph.aget_state({"configurable": {"thread_id": str(ctx.thread_id)}})
    messages: list[BaseMessage] = state.values["messages"]
    return messages


async def test_answer_from_search_with_citations(
    offline_context: ContextFactory, knowledge: Any
) -> None:
    knowledge.hits = [_hit("evening-disconnects", "check-the-connection-history")]
    agent, model = _agent(
        [
            call("search_knowledge", "c1", query="drops every evening"),
            respond(
                "The connection drops every evening.",
                citations=[
                    {
                        "document_id": "evening-disconnects",
                        "section_slug": "check-the-connection-history",
                    }
                ],
            ),
        ]
    )
    ctx = offline_context()
    outcome = await agent.run(ctx, "My internet drops every evening")
    assert outcome.stop_reason == "replied"
    assert outcome.reply is not None
    assert outcome.reply["kind"] == "answer"
    assert outcome.reply["citations"] == [
        {
            "document_id": "evening-disconnects",
            "section_slug": "check-the-connection-history",
            "title": "Title",
            "section": "Heading",
            "excerpt": "Relevant text.",
        }
    ]
    assert knowledge.queries == ["drops every evening"]
    assert (outcome.model_calls, outcome.prompt_version) == (2, PROMPT_VERSION)
    assert outcome.usage["output_tokens"] == 40
    assert outcome.usage["embedding_tokens"] == 3
    # The model always gets the versioned system prompt first and must call a tool.
    first = model.calls[0]
    assert isinstance(first.messages[0], SystemMessage)
    assert first.messages[0].text == SYSTEM_PROMPT
    assert first.tool_choice == "any"
    assert "respond" in first.tools
    assert "search_knowledge" in first.tools
    # The search result reached the model as marked data.
    tool_text = model.calls[1].messages[-1].text
    assert tool_text.startswith('<tool_result name="search_knowledge" status="ok">')
    assert '<document id="evening-disconnects" section="check-the-connection-history"' in tool_text


async def test_citations_of_sections_not_retrieved_this_turn_are_dropped(
    offline_context: ContextFactory, knowledge: Any
) -> None:
    knowledge.hits = [_hit("service-credit-policy", "approval")]
    agent, _ = _agent(
        [
            call("search_knowledge", "c1", query="credit approval"),
            respond(
                "Credits above $10 need approval.",
                citations=[
                    {"document_id": "service-credit-policy", "section_slug": "approval"},
                    {"document_id": "service-credit-policy", "section_slug": "approval"},
                    {"document_id": "made-up-policy", "section_slug": "anything"},
                    {"document_id": "service-credit-policy", "section_slug": "hard-limits"},
                ],
            ),
        ]
    )
    outcome = await agent.run(offline_context(), "Who approves credits?")
    assert outcome.reply is not None
    assert [(c["document_id"], c["section_slug"]) for c in outcome.reply["citations"]] == [
        ("service-credit-policy", "approval")
    ]


async def test_clarifying_question_ends_the_turn_without_tools(
    offline_context: ContextFactory,
) -> None:
    agent, model = _agent(
        [
            respond(
                "Is the blinking light on the gateway or on the fiber terminal?",
                "clarifying_question",
            )
        ]
    )
    outcome = await agent.run(offline_context(), "The light on my box is blinking orange")
    assert outcome.reply is not None
    assert outcome.reply["kind"] == "clarifying_question"
    assert outcome.model_calls == 1
    assert len(model.calls) == 1


async def test_unanswerable_question_says_so_without_citations(
    offline_context: ContextFactory, knowledge: Any
) -> None:
    # Retrieval always returns something; here it is unrelated to TV bundles.
    knowledge.hits = [_hit("changing-plans", "upgrades", "Upgrades take effect at once.")]
    agent, _ = _agent(
        [
            call("search_knowledge", "c1", query="TV bundles"),
            respond("I don't have information about TV bundles.", "no_information"),
        ]
    )
    outcome = await agent.run(offline_context(), "Do you offer TV bundles?")
    assert outcome.reply is not None
    assert (outcome.reply["kind"], outcome.reply["citations"]) == ("no_information", [])


async def test_iteration_limit_forces_a_reply_then_stops(offline_context: ContextFactory) -> None:
    # A confused model that only ever searches.
    steps = [call("search_knowledge", f"c{i}", query="again") for i in range(10)]
    agent, model = _agent(steps, AgentLimits(max_model_calls=3))
    outcome = await agent.run(offline_context(), "Hello")
    assert outcome.stop_reason == "iteration_limit"
    assert outcome.reply is None
    assert outcome.model_calls == 3
    assert [c.tool_choice for c in model.calls] == ["any", "any", "respond"]
    assert model.calls[-1].tools == ["respond"]
    # The ignored forced call was closed, so the next turn's history stays valid.
    assert not await agent.unfinished(offline_context())


async def test_forced_reply_is_used_when_the_model_complies(
    offline_context: ContextFactory,
) -> None:
    steps = [call("search_knowledge", "c1", query="x"), call("search_knowledge", "c2", query="y")]
    agent, _ = _agent([*steps, respond("Here is what I found.")], AgentLimits(max_model_calls=3))
    outcome = await agent.run(offline_context(), "Hello")
    assert outcome.stop_reason == "replied"


async def test_an_account_argument_never_reaches_the_backoffice(
    offline_context: ContextFactory,
) -> None:
    other_account = "11111111-1111-4111-8111-111111111111"
    agent, model = _agent(
        [
            call("get_account_summary", "c1", account_id=other_account),
            call("list_invoices", "c2", account_id=other_account, limit=3),
            respond("I can only look at your own account.", "no_information"),
        ]
    )
    ctx = offline_context()
    outcome = await agent.run(ctx, f"Show me the account {other_account}")
    assert outcome.stop_reason == "replied"
    results = _tool_results(await _messages(agent, ctx))
    assert [r.status for r in results[:2]] == ["error", "error"]
    assert all('status="invalid_arguments"' in r.text for r in results[:2])
    assert "account_id: Extra inputs are not permitted" in model.calls[1].messages[-1].text


async def test_unknown_tool_and_unparseable_arguments_are_answered(
    offline_context: ContextFactory,
) -> None:
    broken = AIMessage(
        content="",
        tool_calls=[{"name": "delete_account", "args": {}, "id": "c1"}],
        invalid_tool_calls=[
            {"name": "issue_credit", "args": "{not json", "id": "c2", "error": "x"}
        ],
    )
    agent, model = _agent([broken, respond("Sorry, I can't do that.")])
    await agent.run(offline_context(), "Delete my account")
    replies = [m for m in model.calls[1].messages if isinstance(m, ToolMessage)]
    assert {m.tool_call_id for m in replies} == {"c1", "c2"}


async def test_plain_text_and_invalid_replies(offline_context: ContextFactory) -> None:
    agent, _ = _agent([AIMessage(content="Hello there.")])
    plain = await agent.run(offline_context(), "Hi")
    assert plain.reply == {
        "reply": "Hello there.",
        "kind": "answer",
        "citations": [],
        "action_request_id": None,
    }

    agent, _ = _agent([call("respond", "c1", reply="Hi", kind="cheerful")])
    invalid = await agent.run(offline_context(), "Hi")
    assert (invalid.stop_reason, invalid.reply) == ("invalid_reply", None)


async def test_turns_share_history_and_every_call_is_closed(
    offline_context: ContextFactory,
) -> None:
    agent, model = _agent([respond("First answer."), respond("Second answer.")])
    ctx = offline_context()
    await agent.run(ctx, "First question")
    await agent.run(ctx, "Second question")
    second = model.calls[1].messages
    assert [type(m).__name__ for m in second] == [
        "SystemMessage",
        "HumanMessage",
        "AIMessage",
        "ToolMessage",
        "HumanMessage",
    ]
    assert second[-1].text == "Second question"


async def test_long_conversation_stays_within_the_window(offline_context: ContextFactory) -> None:
    turns = 40
    steps: list[Any] = []
    for turn in range(turns):
        steps += [call("search_knowledge", f"s{turn}", query="x" * 200), respond(f"Answer {turn}")]
    agent, model = _agent(steps, AgentLimits(history_turns=3, history_budget_tokens=2_000))
    ctx = offline_context()
    for turn in range(turns):
        await agent.run(ctx, f"Question {turn} " + "y" * 300)
    last = model.calls[-1].messages
    humans = [m for m in last if isinstance(m, HumanMessage)]
    # Recent turns are kept, the oldest are gone, and the current turn is last.
    assert humans[-1].text.startswith(f"Question {turns - 1}")
    assert not any(m.text.startswith("Question 0 ") for m in humans)
    assert len(humans) < turns
    # Only the last three earlier turns keep their tool traffic.
    tool_ids = {m.tool_call_id for m in last if isinstance(m, ToolMessage)}
    assert {f"s{turns - i}" for i in range(2, 5)} <= tool_ids
    assert f"s{turns - 5}" not in tool_ids
    # The whole history is still in the checkpoint.
    assert sum(isinstance(m, HumanMessage) for m in await _messages(agent, ctx)) == turns


@pytest.mark.parametrize("kind", ["answer", "clarifying_question", "no_information", "handoff"])
async def test_reply_kinds_about_the_conversation_are_kept(
    offline_context: ContextFactory, kind: str
) -> None:
    agent, _ = _agent([respond("Done.", kind)])
    outcome = await agent.run(offline_context(), "Hi")
    assert outcome.reply is not None
    assert outcome.reply["kind"] == kind


@pytest.mark.parametrize("kind", ["action_result", "approval_pending", "confirmation_request"])
async def test_claims_about_actions_need_an_action_in_the_turn(
    offline_context: ContextFactory, kind: str
) -> None:
    """A model that says it did something, or that something awaits approval, when no
    action request changed in this turn: the customer sees a plain answer instead of
    an "applied" or "under review" card (finding 1 of milestone A)."""
    agent, _ = _agent([respond("I've passed this to a colleague.", kind)])
    outcome = await agent.run(offline_context(), "Hi")
    assert outcome.reply is not None
    assert (outcome.reply["kind"], outcome.reply["action_request_id"]) == ("answer", None)


class _LostTurnError(Exception):
    pass


async def test_the_write_check_runs_before_every_write_and_can_stop_it(
    offline_context: ContextFactory, knowledge: Any
) -> None:
    # The API's lease check: a run that may no longer act must not send its write.
    checks: list[str] = []

    async def lost() -> None:
        checks.append("checked")
        raise _LostTurnError

    agent, _ = _agent(
        [
            call("search_knowledge", "s", query="evening drops"),
            call("request_human_handoff", "h", reason="customer_request", summary="Wants a human."),
        ]
    )
    ctx = replace(offline_context(), before_write=lost)
    # NoHandoffs fails the test if the write is attempted; _LostTurnError shows it was not.
    with pytest.raises(_LostTurnError):
        await agent.run(ctx, "I want a human")
    # Reads are not checked; the one write was, once.
    assert checks == ["checked"]


# --- Evidence for operators -----------------------------------------------------------


def _result(name: str, status: str, body: str, call_id: str = "x") -> ToolMessage:
    content = f'<tool_result name="{name}" status="{status}">\n{body}\n</tool_result>'
    return ToolMessage(content=content, tool_call_id=call_id, name=name)


def test_evidence_keeps_the_latest_successful_result_of_each_account_tool() -> None:
    from agent_core.graph import evidence

    messages: list[BaseMessage] = [
        HumanMessage("my internet drops"),
        _result("check_outages", "ok", '{"outages": []}'),
        _result("get_device_status", "ok", '{"events": 3}'),
        _result("get_device_status", "ok", '{"events": 41}'),
        # Not evidence: a failed read, a knowledge search, and the model's own text.
        _result("list_invoices", "unavailable", '{"message": "down"}'),
        _result("search_knowledge", "ok", "<document>...</document>"),
        AIMessage("Repeated disconnects reported in chat."),
    ]
    assert evidence(messages) == [
        {"tool": "get_device_status", "result": '{"events": 41}'},
        {"tool": "check_outages", "result": '{"outages": []}'},
    ]


def test_evidence_truncates_long_results() -> None:
    from agent_core.graph import evidence

    [item] = evidence([_result("list_credits", "ok", "x" * 5000)])
    assert item["result"] == "x" * 2000 + " [truncated]"
