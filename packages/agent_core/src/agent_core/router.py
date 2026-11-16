"""The agent's model calls: a primary model, an optional fallback from another provider.

**When the fallback is used.** A transient failure of the primary (timeout, connection
error, 429, 5xx), or the primary's circuit breaker being open, sends the call to the
fallback. Only before the first reply text has reached the customer: switching after
that would start a second, different reply on top of the first, so such a failure
fails the turn as before. Every switch is counted (`degraded.events`, mode
`model_fallback`) and marked on the call's span.

**Without a fallback**, a transient failure is retried once on the primary, with
backoff or the provider's Retry-After, if the turn's deadline allows. The SDKs' own
retries are off (`max_retries=0`), so this is the only layer that retries.

**The safety rule.** A fallback model answers customers with the same tools and
policy, so it must have passed the safety suite (16 cases, 3 repetitions) before it
can be configured: `SAFETY_APPROVED_FALLBACKS` names each approved model with the
results folder that shows it passed, and the API refuses any other.

**Portable history.** The conversation history holds the primary provider's messages,
which can carry provider-specific content (OpenAI reasoning items, for example). The
fallback gets the same history with only text and tool calls.
"""

import asyncio
import logging
import time
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import httpx
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.runnables import Runnable
from langgraph.types import StreamWriter
from opentelemetry.trace import SpanKind

from agent_core import pricing, resilience
from agent_core.events import AgentEvent
from agent_core.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    DeadlineExceededError,
    RetryPolicy,
    RetryReason,
)
from agent_core.telemetry import tracer
from northwind_observability import metrics
from northwind_observability.metrics import record_degraded

logger = logging.getLogger(__name__)

# Models that passed the safety suite as a fallback, with the run that shows it. A
# model is added here only in the commit that records its passing run.
SAFETY_APPROVED_FALLBACKS: dict[str, str] = {}

_TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
# Exception class names of provider SDKs for failures to reach the provider, matched by
# name so agent_core needs neither SDK: openai.APIConnectionError, APITimeoutError.
_TRANSIENT_NAMES = frozenset({"APIConnectionError", "APITimeoutError"})


class ModelUnavailableError(Exception):
    """No model could answer: the primary failed and no fallback could take over."""


@dataclass
class ModelOption:
    model: BaseChatModel
    name: str
    # One breaker per model and process; by default named after the model.
    breaker: CircuitBreaker | None = None

    def __post_init__(self) -> None:
        if self.breaker is None:
            self.breaker = CircuitBreaker(f"model:{self.name}")

    @property
    def provider(self) -> str:
        return pricing.provider_of(self.name)

    @property
    def guard(self) -> CircuitBreaker:
        assert self.breaker is not None  # noqa: S101 - set in __post_init__
        return self.breaker


@dataclass(frozen=True)
class CallUsage:
    input_tokens: int = 0
    # Part of input_tokens served from the provider's prompt cache.
    cached_input_tokens: int = 0
    output_tokens: int = 0
    # Part of output_tokens the model spent reasoning before it wrote anything visible:
    # they are generated (and paid for) before the first tool call or reply text.
    reasoning_tokens: int = 0
    cost_usd: float = 0.0


@dataclass(frozen=True)
class Answer:
    message: AIMessage
    # The model that answered, as the provider reported it, and whether it was the
    # fallback.
    model: str
    fallback: bool
    usage: CallUsage


def call_usage(message: AIMessage, model: str) -> CallUsage:
    """Tokens and expected cost of one call, from the provider's usage report."""
    metadata = message.usage_metadata
    if not metadata:
        return CallUsage()
    cached = metadata.get("input_token_details", {}).get("cache_read", 0) or 0
    reasoning = metadata.get("output_token_details", {}).get("reasoning", 0) or 0
    return CallUsage(
        input_tokens=metadata["input_tokens"],
        cached_input_tokens=cached,
        output_tokens=metadata["output_tokens"],
        reasoning_tokens=reasoning,
        cost_usd=pricing.call_cost(
            model, metadata["input_tokens"], cached, metadata["output_tokens"]
        ),
    )


def is_transient(exc: BaseException) -> bool:
    """A failure that may pass: worth retrying or handing to the fallback."""
    if isinstance(exc, DeadlineExceededError):
        return False  # no time left for anyone
    if isinstance(exc, TimeoutError | httpx.TransportError | ConnectionError):
        return True
    # By class name along the hierarchy, without importing provider SDKs here:
    # langchain-openai re-raises the SDK's errors as subclasses with other names
    # (OpenAIConnectionError, OpenAITimeoutError), which an exact-name check missed.
    if any(cls.__name__ in _TRANSIENT_NAMES for cls in type(exc).__mro__):
        return True
    status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
    return isinstance(status, int) and status in _TRANSIENT_STATUSES


def _retry_after(exc: BaseException) -> float | None:
    response = getattr(exc, "response", None)
    headers = getattr(response, "headers", None)
    if headers is None:
        return None
    return resilience.parse_retry_after(headers.get("retry-after"))


def _reason(exc: BaseException) -> RetryReason:
    if isinstance(exc, TimeoutError):
        return "timeout"
    if _retry_after(exc) is not None:
        return "retry_after"
    if getattr(exc, "status_code", None) or getattr(exc, "code", None):
        return "5xx"
    return "connect"


def portable(messages: Sequence[BaseMessage]) -> list[BaseMessage]:
    """The history with assistant messages reduced to text and tool calls, which every
    provider's LangChain integration can send."""
    result: list[BaseMessage] = []
    for message in messages:
        if isinstance(message, AIMessage):
            result.append(
                AIMessage(content=message.text, tool_calls=message.tool_calls, id=message.id)
            )
        else:
            result.append(message)
    return result


class _Streamed:
    """Wraps the stream writer and remembers whether reply text was sent."""

    def __init__(self, emit: StreamWriter) -> None:
        self._emit = emit
        self.sent = False

    def __call__(self, event: AgentEvent) -> None:
        self.sent = True
        self._emit(event)


# The function that streams one call (graph._call_model), passed in to avoid a cycle.
CallModel = Any


class ModelRouter:
    def __init__(
        self,
        primary: ModelOption,
        fallback: ModelOption | None = None,
        *,
        timeout_seconds: float = 30.0,
        retry: RetryPolicy | None = None,
    ) -> None:
        self.primary = primary
        self.fallback = fallback
        self._timeout = timeout_seconds
        # Two attempts on the primary when there is no fallback to turn to.
        self._retry = retry or RetryPolicy(max_attempts=2, base_seconds=0.5, cap_seconds=2.0)

    async def call(
        self,
        call_model: CallModel,
        tools: list[dict[str, Any]],
        tool_choice: str,
        messages: list[BaseMessage],
        emit: StreamWriter,
        *,
        call_number: int,
    ) -> Answer:
        streamed = _Streamed(emit)
        attempt = 0
        while True:
            attempt += 1
            try:
                self.primary.guard.before_call()
            except CircuitOpenError:
                if self.fallback is None:
                    raise ModelUnavailableError("the primary model's breaker is open") from None
                logger.warning("primary model breaker open: calling the fallback")
                return await self._fallback(
                    call_model, tools, tool_choice, messages, streamed, call_number, "breaker_open"
                )
            try:
                message = await self._attempt(
                    self.primary, call_model, tools, tool_choice, messages, streamed, call_number
                )
            except Exception as exc:
                transient = is_transient(exc)
                if transient:
                    self.primary.guard.record_failure()
                else:
                    self.primary.guard.release_probe()
                if not transient or streamed.sent:
                    raise
                if self.fallback is not None:
                    logger.warning(
                        "primary model failed (%s): calling the fallback", type(exc).__name__
                    )
                    return await self._fallback(
                        call_model,
                        tools,
                        tool_choice,
                        messages,
                        streamed,
                        call_number,
                        type(exc).__name__,
                    )
                delay = self._retry.delay(attempt, _retry_after(exc))
                if delay is None:
                    raise
                resilience.record_retry("model", _reason(exc))
                await asyncio.sleep(delay)
                continue
            self.primary.guard.record_success()
            return _answer(message, self.primary.name, fallback=False)

    async def _fallback(
        self,
        call_model: CallModel,
        tools: list[dict[str, Any]],
        tool_choice: str,
        messages: list[BaseMessage],
        streamed: _Streamed,
        call_number: int,
        cause: str,
    ) -> Answer:
        assert self.fallback is not None  # noqa: S101 - checked by the caller
        record_degraded("model_fallback")
        option = self.fallback
        try:
            option.guard.before_call()
        except CircuitOpenError:
            raise ModelUnavailableError("both models' breakers are open") from None
        try:
            message = await self._attempt(
                option,
                call_model,
                tools,
                tool_choice,
                portable(messages),
                streamed,
                call_number,
                fallback_cause=cause,
            )
        except Exception as exc:
            if is_transient(exc):
                option.guard.record_failure()
            else:
                option.guard.release_probe()
            raise
        option.guard.record_success()
        return _answer(message, option.name, fallback=True)

    async def _attempt(
        self,
        option: ModelOption,
        call_model: CallModel,
        tools: list[dict[str, Any]],
        tool_choice: str,
        messages: list[BaseMessage],
        emit: StreamWriter,
        call_number: int,
        *,
        fallback_cause: str | None = None,
    ) -> AIMessage:
        attributes: dict[str, Any] = {
            "gen_ai.operation.name": "chat",
            "gen_ai.provider.name": option.provider,
            "gen_ai.request.model": option.name,
            "northwind.model_call": call_number,
            "northwind.fallback": fallback_cause is not None,
        }
        if fallback_cause is not None:
            attributes["northwind.fallback.cause"] = fallback_cause
        labels = {"provider": option.provider, "model": option.name}
        with tracer.start_as_current_span(
            f"chat {option.name}", kind=SpanKind.CLIENT, attributes=attributes
        ) as span:
            bound: Runnable[LanguageModelInput, AIMessage] = option.model.bind_tools(
                tools, tool_choice=tool_choice
            )
            started = time.monotonic()
            try:
                async with asyncio.timeout(resilience.call_timeout(self._timeout)):
                    message: AIMessage = await call_model(bound, messages, emit)
            except Exception as exc:
                metrics.model_calls.add(
                    1, labels | {"outcome": "error", "error": type(exc).__name__}
                )
                raise
            answered_by = _answered_by(message, option.name)
            usage = call_usage(message, answered_by)
            labels = {"provider": pricing.provider_of(answered_by), "model": answered_by}
            metrics.model_calls.add(1, labels | {"outcome": "ok"})
            metrics.model_call_duration.record(time.monotonic() - started, labels)
            uncached = usage.input_tokens - usage.cached_input_tokens
            metrics.model_tokens.add(uncached, labels | {"type": "input"})
            metrics.model_tokens.add(usage.cached_input_tokens, labels | {"type": "cached_input"})
            metrics.model_tokens.add(usage.output_tokens, labels | {"type": "output"})
            metrics.model_cost.add(usage.cost_usd, labels)
            span.set_attributes(
                {
                    "gen_ai.response.model": answered_by,
                    "gen_ai.provider.name": pricing.provider_of(answered_by),
                    # The scripted model's tokens are recorded but charged to nobody.
                    "northwind.billable": pricing.billable(answered_by),
                    "gen_ai.usage.input_tokens": usage.input_tokens,
                    "gen_ai.usage.cache_read.input_tokens": usage.cached_input_tokens,
                    "gen_ai.usage.output_tokens": usage.output_tokens,
                    "gen_ai.usage.reasoning.output_tokens": usage.reasoning_tokens,
                    "northwind.cost_usd": usage.cost_usd,
                    # Tool names only (never arguments): which step the call chose,
                    # so a trace shows how many calls came before the reply.
                    "northwind.response.tool_calls": [c["name"] for c in message.tool_calls],
                }
            )
            return message


def _answered_by(message: AIMessage, requested: str) -> str:
    return str(message.response_metadata.get("model_name") or requested)


def _answer(message: AIMessage, requested: str, *, fallback: bool) -> Answer:
    model = _answered_by(message, requested)
    return Answer(message, model, fallback, call_usage(message, model))
