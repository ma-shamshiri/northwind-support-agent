"""Prefetch (milestone E): the common read tools run before the first model call."""

import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace

from langchain_core.messages import AIMessage, SystemMessage, ToolMessage
from langgraph.checkpoint.memory import InMemorySaver

from agent_core.actions import ActionRunner
from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext
from agent_core.graph import PREFETCH_NOTE, PREFETCH_TOOLS, Agent, AgentLimits
from agent_core.testing import FakeActions, ScriptedChatModel, call, respond

Sandbox = Callable[[str], Awaitable[uuid.UUID]]
ContextFactory = Callable[..., AgentContext]


def _agent(steps: list[object], *, prefetch: bool = True) -> tuple[Agent, ScriptedChatModel]:
    model = ScriptedChatModel(steps=steps)
    agent = Agent(
        model,
        model_name="scripted",
        checkpointer=InMemorySaver(),
        limits=AgentLimits(prefetch=prefetch),
    )
    return agent, model


def _results(messages: Sequence[object]) -> dict[str, str]:
    return {m.name or "": m.text for m in messages if isinstance(m, ToolMessage)}


async def test_the_read_tools_run_before_the_first_model_call(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    account = await sandbox("billing_question")
    agent, model = _agent([respond("You are on Fiber 300.")])

    outcome = await agent.run(context_for(account), "Which plan am I on?")

    assert outcome.model_calls == 1
    seen = model.calls[0].messages
    results = _results(seen)
    assert set(results) == set(PREFETCH_TOOLS)
    assert all('status="ok"' in text for text in results.values())
    assert any(isinstance(m, SystemMessage) and m.text == PREFETCH_NOTE for m in seen)
    # The calls are the system's, marked as such, and every one has its result.
    prefetch = next(m for m in seen if isinstance(m, AIMessage))
    assert all((c["id"] or "").startswith("prefetch_") for c in prefetch.tool_calls)
    assert {c["id"] for c in prefetch.tool_calls} == {
        m.tool_call_id for m in seen if isinstance(m, ToolMessage)
    }


async def test_a_prefetched_section_can_be_cited(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    account = await sandbox("billing_question")

    def answer(messages: list[object]) -> AIMessage:
        # The first section the prefetched search returned.
        text = _results(messages)["search_knowledge"]
        document = text.split('<document id="')[1].split('"')[0]
        section = text.split(' section="')[1].split('"')[0]
        return respond(
            "Error E-104 means the fibre signal is lost.",
            citations=[{"document_id": document, "section_slug": section}],
        )

    agent, _ = _agent([answer])

    outcome = await agent.run(context_for(account), "What does gateway error E-104 mean?")

    assert outcome.reply is not None
    assert len(outcome.reply["citations"]) == 1


async def test_no_prefetch_while_a_request_waits_for_the_customer(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    """A confirmation must stay the model's first step in the turn, before any
    document or tool result, so a waiting request turns the prefetch off."""
    account = await sandbox("billing_question")

    def credit(messages: list[object]) -> AIMessage:
        invoices = _results(messages)["list_invoices"]
        invoice_id = invoices.split('"id": "')[1].split('"')[0]
        return call(
            "issue_credit",
            "cr",
            invoice_id=invoice_id,
            amount_cents=500,
            reason_code="service_issue",
            amount_basis="customer_request",
        )

    def confirm(messages: list[object]) -> AIMessage:
        waiting = next(
            m.text
            for m in messages
            if isinstance(m, ToolMessage) and "awaiting_confirmation" in m.text
        )
        request_id = waiting.split('"request_id": "')[1].split('"')[0]
        return call("confirm_action", "ok", request_id=request_id)

    agent, model = _agent(
        [
            credit,
            respond("I can credit $5.00. Shall I?"),
            confirm,
            respond("Done.", "action_result"),
        ]
    )
    fake = FakeActions(ActionRunner(InMemorySaver()))
    ctx = replace(context_for(account), actions=fake)
    fake.ctx = ctx

    fake.next_turn()
    await agent.run(ctx, "Please credit $5")
    fake.next_turn()
    done = await agent.run(ctx, "Yes please")

    turn = model.calls[2].messages
    after_customer = turn[max(i for i, m in enumerate(turn) if m.type == "human") + 1 :]
    assert after_customer == []  # nothing between the customer's "yes" and the model
    assert not any(isinstance(m, SystemMessage) and m.text == PREFETCH_NOTE for m in turn)
    assert done.reply is not None
    assert done.reply["kind"] == "action_result"
    assert [c.amount_cents for c in await backoffice_client.credits(account)] == [500]


async def test_prefetch_is_off_unless_configured(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    account = await sandbox("billing_question")
    agent, model = _agent([respond("You are on Fiber 300.")], prefetch=False)

    await agent.run(context_for(account), "Which plan am I on?")

    assert _results(model.calls[0].messages) == {}
