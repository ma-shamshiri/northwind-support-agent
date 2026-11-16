"""The model router: fallback on transient failures, only before any reply text, counted."""

from collections.abc import AsyncIterator, Callable
from typing import Any

import pytest
from langchain_core.callbacks import AsyncCallbackManagerForLLMRun
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from langchain_core.outputs import ChatGenerationChunk
from langgraph.checkpoint.memory import InMemorySaver

from agent_core.context import AgentContext
from agent_core.graph import Agent, AgentLimits
from agent_core.resilience import CircuitBreaker
from agent_core.router import ModelOption, is_transient, portable
from agent_core.testing import ScriptedChatModel, chunked, respond
from northwind_observability.testing import Metrics, Spans

ContextFactory = Callable[[], AgentContext]


class ProviderError(Exception):
    """Shaped like the SDKs' status errors (openai.APIStatusError, google APIError)."""

    def __init__(self, status_code: int) -> None:
        super().__init__(f"status {status_code}")
        self.status_code = status_code


class FailsMidReply(ScriptedChatModel):
    """Streams the start of a reply, then the connection drops."""

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        reply = respond("Your connection drops because of an evening congestion pattern.")
        for chunk in chunked(reply, 7)[:4]:
            yield ChatGenerationChunk(message=chunk)
        raise ProviderError(503)


def _agent(primary: ScriptedChatModel, fallback: ScriptedChatModel | None) -> Agent:
    return Agent(
        primary,
        model_name="gpt-6.1-sol",
        checkpointer=InMemorySaver(),
        limits=AgentLimits(model_timeout_seconds=5),
        fallback=(
            ModelOption(fallback, "gemini-3.6-flash", CircuitBreaker("fallback-test"))
            if fallback is not None
            else None
        ),
    )


async def test_a_timeout_of_the_primary_is_answered_by_the_fallback(
    offline_context: ContextFactory, metrics: Metrics, spans: Spans
) -> None:
    primary = ScriptedChatModel(steps=[TimeoutError()])
    fallback = ScriptedChatModel(steps=[respond("Hello from the fallback.")])
    before = metrics.value("degraded.events", mode="model_fallback")

    outcome = await _agent(primary, fallback).run(offline_context(), "Hi")

    assert outcome.reply is not None
    assert outcome.reply["reply"] == "Hello from the fallback."
    assert metrics.value("degraded.events", mode="model_fallback") == before + 1
    span = spans.one("chat gemini-3.6-flash")
    assert span.attributes is not None
    assert span.attributes["northwind.fallback"] is True
    assert span.attributes["northwind.fallback.cause"] == "TimeoutError"


@pytest.mark.parametrize("status", [429, 500, 502, 503, 504])
async def test_server_errors_and_rate_limits_go_to_the_fallback(
    offline_context: ContextFactory, status: int
) -> None:
    primary = ScriptedChatModel(steps=[ProviderError(status)])
    fallback = ScriptedChatModel(steps=[respond("Fallback.")])

    outcome = await _agent(primary, fallback).run(offline_context(), "Hi")

    assert outcome.reply is not None
    assert outcome.reply["reply"] == "Fallback."


@pytest.mark.parametrize("status", [400, 401, 403, 404])
async def test_a_request_error_does_not_switch_models(
    offline_context: ContextFactory, status: int
) -> None:
    # Our request is wrong (or our key): the other provider would not fix that.
    primary = ScriptedChatModel(steps=[ProviderError(status)])
    fallback = ScriptedChatModel(steps=[respond("Fallback.")])

    with pytest.raises(ProviderError):
        await _agent(primary, fallback).run(offline_context(), "Hi")

    assert fallback.calls == []


async def test_a_failure_after_reply_text_was_sent_does_not_switch(
    offline_context: ContextFactory,
) -> None:
    # A second reply on top of the first would confuse the customer: the turn fails.
    primary = FailsMidReply(steps=[])
    fallback = ScriptedChatModel(steps=[respond("Fallback.")])
    events: list[object] = []

    async def collect() -> None:
        async for event in _agent(primary, fallback).stream(offline_context(), "Hi"):
            events.append(event)

    with pytest.raises(ProviderError):
        await collect()

    assert events
    assert fallback.calls == []


async def test_an_open_breaker_goes_straight_to_the_fallback(
    offline_context: ContextFactory,
) -> None:
    primary = ScriptedChatModel(steps=[ProviderError(503)] * 5 + [respond("Primary.")])
    fallback = ScriptedChatModel(steps=[], default=respond("Fallback."))
    agent = _agent(primary, fallback)
    for _ in range(5):
        await agent.run(offline_context(), "Hi")
    assert len(primary.calls) == 5

    await agent.run(offline_context(), "Hi again")

    # The primary's breaker opened after five failures and was not called again.
    assert len(primary.calls) == 5
    assert len(fallback.calls) == 6


async def test_without_a_fallback_the_primary_is_retried_once(
    offline_context: ContextFactory, metrics: Metrics
) -> None:
    primary = ScriptedChatModel(steps=[ProviderError(503), respond("Second try.")])
    before = metrics.value("dependency.retries", dependency="model")

    outcome = await _agent(primary, None).run(offline_context(), "Hi")

    assert outcome.reply is not None
    assert outcome.reply["reply"] == "Second try."
    assert metrics.value("dependency.retries", dependency="model") == before + 1


async def test_without_a_fallback_a_second_failure_fails_the_turn(
    offline_context: ContextFactory,
) -> None:
    primary = ScriptedChatModel(steps=[ProviderError(503), ProviderError(503)])

    with pytest.raises(ProviderError):
        await _agent(primary, None).run(offline_context(), "Hi")

    assert len(primary.calls) == 2


def test_the_fallback_gets_text_and_tool_calls_only() -> None:
    reasoning = AIMessage(
        content=[
            {"type": "reasoning", "id": "rs_1", "summary": []},
            {"type": "text", "text": "Let me check."},
        ],
        tool_calls=[{"name": "get_account_summary", "args": {}, "id": "c1"}],
        additional_kwargs={"reasoning": {"id": "rs_1"}},
        response_metadata={"model_name": "gpt-6.1-sol"},
    )
    history = [
        HumanMessage("Hi"),
        reasoning,
        ToolMessage("ok", tool_call_id="c1", name="get_account_summary"),
    ]

    converted = portable(history)

    assert converted[0] is history[0]
    assert converted[2] is history[2]
    assistant = converted[1]
    assert isinstance(assistant, AIMessage)
    assert assistant.content == "Let me check."
    assert assistant.tool_calls == reasoning.tool_calls
    assert assistant.additional_kwargs == {}


def test_transient_failures() -> None:
    assert is_transient(TimeoutError())
    assert is_transient(ConnectionError())
    assert is_transient(ProviderError(503))
    assert not is_transient(ProviderError(400))
    assert not is_transient(ValueError("bad reply"))


def test_a_subclass_of_a_transient_provider_error_is_transient() -> None:
    """Integrations re-raise provider errors as subclasses with names of their own."""

    class APIConnectionError(Exception):  # the SDK's name
        pass

    class WrappedConnectionError(APIConnectionError):  # an integration's wrapper
        pass

    assert is_transient(WrappedConnectionError())
