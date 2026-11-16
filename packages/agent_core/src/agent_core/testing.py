"""A scripted chat model for deterministic tests: no network, no cost.

CI and the normal test suite never call a real model. Each step of the script is the
model's next response: a fixed AIMessage, a function of the messages the model
received (to use an ID a tool returned), an awaitable function (to simulate a slow
model), or an exception (to simulate a failing provider). The model records what it
was asked and which tools were offered, so tests can check the forced reply and the
history window.

Streamed like a real provider: text and tool-call arguments arrive in chunks of
`chunk_size` characters (arguments as JSON, as OpenAI sends them), with token usage on
the last chunk, so the graph's partial-reply parsing runs in every test. `chunk_delay`
makes the streaming visible in the scripted demo mode.

It lives in the package, not in a conftest, because the API's tests use it too and
test modules cannot import another member's conftest.
"""

import asyncio
import inspect
import json
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolCall, ToolCallChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field, PrivateAttr

from agent_core.context import ActionView, AgentContext
from agent_core.policy import CREDIT_APPROVAL_THRESHOLD_CENTS

if TYPE_CHECKING:
    from agent_core.actions import ActionRunner

Step = (
    AIMessage
    | Exception
    | Callable[[list[BaseMessage]], AIMessage]
    | Callable[[list[BaseMessage]], Awaitable[AIMessage]]
)

OUTPUT_TOKENS = 20


@dataclass(frozen=True)
class ModelCall:
    messages: list[BaseMessage]
    tools: list[str]
    tool_choice: str | None


def call(name: str, call_id: str, **args: Any) -> AIMessage:
    """A response with one tool call."""
    return AIMessage(content="", tool_calls=[ToolCall(name=name, args=args, id=call_id)])


def calls(*items: tuple[str, str, dict[str, Any]]) -> AIMessage:
    """A response with several tool calls in one message."""
    return AIMessage(
        content="",
        tool_calls=[ToolCall(name=name, args=args, id=call_id) for name, call_id, args in items],
    )


def respond(
    reply: str, kind: str = "answer", call_id: str = "call_respond", **extra: Any
) -> AIMessage:
    return call("respond", call_id, reply=reply, kind=kind, **extra)


def _pieces(text: str, size: int) -> list[str]:
    return [text[i : i + size] for i in range(0, len(text), size)] or [""]


def chunked(message: AIMessage, size: int) -> list[AIMessageChunk]:
    """The message as a provider would stream it. Summing the chunks gives it back."""
    chunks = [AIMessageChunk(content=piece) for piece in _pieces(message.text, size) if piece]
    raw_calls: list[tuple[str | None, str | None, str]] = [
        (c["name"], c["id"], json.dumps(c["args"])) for c in message.tool_calls
    ]
    raw_calls += [
        (c.get("name"), c.get("id"), c.get("args") or "") for c in message.invalid_tool_calls
    ]
    for index, (name, call_id, arguments) in enumerate(raw_calls):
        for position, piece in enumerate(_pieces(arguments, size)):
            first = position == 0
            chunks.append(
                AIMessageChunk(
                    content="",
                    tool_call_chunks=[
                        ToolCallChunk(
                            name=name if first else None,
                            args=piece,
                            id=call_id if first else None,
                            index=index,
                        )
                    ],
                )
            )
    # Usage and metadata once, on a closing chunk: metadata strings are concatenated
    # when chunks are summed.
    chunks.append(
        AIMessageChunk(
            content="",
            usage_metadata=message.usage_metadata,
            response_metadata=message.response_metadata,
            chunk_position="last",
        )
    )
    return chunks


class ScriptedChatModel(BaseChatModel):
    steps: list[Any]
    # Used whenever the script is empty, for tests that only need some valid reply.
    default: Any = None
    chunk_size: int = Field(default=7, gt=0)
    chunk_delay: float = Field(default=0.0, ge=0)
    # Reported as the responding model, so cost tests can use a priced model's name.
    model_name: str = "scripted"
    # Part of the reported input tokens to report as served from the prompt cache.
    cached_input_tokens: int = Field(default=0, ge=0)
    # Part of the reported output tokens to report as reasoning (hidden thinking).
    reasoning_tokens: int = Field(default=0, ge=0, le=OUTPUT_TOKENS)
    _calls: list[ModelCall] = PrivateAttr(default_factory=list)
    _tools: list[str] = PrivateAttr(default_factory=list)
    _tool_choice: str | None = PrivateAttr(default=None)

    @property
    def _llm_type(self) -> str:
        return "scripted"

    @property
    def calls(self) -> list[ModelCall]:
        return self._calls

    def bind_tools(
        self,
        tools: Sequence[dict[str, Any] | type | Callable[..., Any] | Any],
        *,
        tool_choice: str | None = None,
        **kwargs: Any,
    ) -> Runnable[LanguageModelInput, AIMessage]:
        # Records the binding for the next call. Shared state, so one graph run at a
        # time per model: enough for tests, which run sequentially.
        self._tools = [tool["function"]["name"] for tool in cast(list[dict[str, Any]], tools)]
        self._tool_choice = tool_choice
        return cast(Runnable[LanguageModelInput, AIMessage], self)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        raise NotImplementedError("the scripted model is async only")

    async def _agenerate(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> ChatResult:
        return ChatResult(generations=[ChatGeneration(message=await self._next(messages))])

    async def _astream(
        self,
        messages: list[BaseMessage],
        stop: list[str] | None = None,
        run_manager: AsyncCallbackManagerForLLMRun | None = None,
        **kwargs: Any,
    ) -> AsyncIterator[ChatGenerationChunk]:
        message = await self._next(messages)
        for chunk in chunked(message, self.chunk_size):
            yield ChatGenerationChunk(message=chunk)
            if self.chunk_delay:
                await asyncio.sleep(self.chunk_delay)

    async def _next(self, messages: list[BaseMessage]) -> AIMessage:
        self._calls.append(ModelCall(list(messages), list(self._tools), self._tool_choice))
        if self.steps:
            step = self.steps.pop(0)
        elif self.default is not None:
            step = self.default
        else:
            raise AssertionError("the script has no more responses")
        if isinstance(step, Exception):
            raise step
        if callable(step):
            produced = step(list(messages))
            step = await produced if inspect.isawaitable(produced) else produced
        message = cast(AIMessage, step).model_copy()
        input_tokens = sum(len(m.text) for m in messages) // 4 + 1
        input_tokens = max(input_tokens, self.cached_input_tokens)
        message.usage_metadata = {
            "input_tokens": input_tokens,
            "output_tokens": OUTPUT_TOKENS,
            "total_tokens": input_tokens + OUTPUT_TOKENS,
            "input_token_details": {"cache_read": self.cached_input_tokens},
            "output_token_details": {"reasoning": self.reasoning_tokens},
        }
        message.response_metadata = {"model_name": self.model_name}
        return message


class FakeActions:
    """In-memory action requests for agent_core tests: the API's rules in miniature.

    The API knows which turn is confirming; this fake is told: tests increase `turn`
    before each customer message (`next_turn`). Actions run through a real
    ActionRunner, so the action graph, its interrupts and its idempotency key are the
    ones the API uses. `combined_cents` stands in for the account's other credits of
    the last 7 days. `approve` and `reject` play the operator."""

    def __init__(self, runner: "ActionRunner") -> None:
        self.runner = runner
        self.ctx: AgentContext | None = None
        self.turn = 0
        self.combined_cents = 0
        self.requests: dict[uuid.UUID, dict[str, Any]] = {}

    def next_turn(self) -> None:
        self.turn += 1

    def _context(self) -> AgentContext:
        if self.ctx is None:
            raise RuntimeError("bind the context first: fake.ctx = ctx")
        return self.ctx

    def _view(self, request: dict[str, Any], message: str = "") -> ActionView:
        if not message and request["result"] is not None:
            message = json.dumps(request["result"]["data"], sort_keys=True)
        return ActionView(
            request_id=request["id"],
            action=request["action"],
            summary=request["summary"],
            status=request["status"],
            message=message or request["status"],
            expires="in 30 minutes",
        )

    async def propose(
        self,
        *,
        call_id: str,
        action: str,
        arguments: dict[str, Any],
        summary: str,
        credit_cents: int | None,
        approval_rule: str | None,
        operator_summary: str | None = None,
        customer_name: str | None = None,
        evidence: list[dict[str, str]] | None = None,
    ) -> ActionView:
        for request in self.requests.values():
            if request["call_id"] == call_id:
                return self._view(request)
            if request["status"] == "proposed":
                request["status"] = "cancelled"
        request = {
            "id": uuid.uuid4(),
            "call_id": call_id,
            "action": action,
            "arguments": arguments,
            "summary": summary,
            "credit_cents": credit_cents,
            "rule": approval_rule,
            "operator_summary": operator_summary,
            "customer_name": customer_name,
            "evidence": evidence,
            "status": "proposed",
            "turn": self.turn,
            "confirmed_turn": None,
            "result": None,
        }
        self.requests[request["id"]] = request
        await self.runner.start(self._context(), request["id"], action, arguments)
        return self._view(request, "Waiting for the customer to confirm.")

    async def confirm(self, request_id: uuid.UUID) -> ActionView:
        request = self.requests.get(request_id)
        if request is None:
            return ActionView(request_id, "unknown", "unknown", "refused", "No such request.")
        if request["status"] != "proposed":
            if request["confirmed_turn"] == self.turn:
                return self._view(request)  # the same confirmation, re-run after a crash
            return self._view({**request, "status": "refused"}, "It is not waiting any more.")
        if request["turn"] == self.turn:
            return self._view({**request, "status": "refused"}, "Confirm in a later message.")
        credit = request["credit_cents"] or 0
        needs = request["rule"] is not None or (
            credit > 0 and self.combined_cents + credit > CREDIT_APPROVAL_THRESHOLD_CENTS
        )
        request["status"] = "pending_approval" if needs else "confirmed"
        request["confirmed_turn"] = self.turn
        return await self._advance(request)

    async def approve(self, request_id: uuid.UUID) -> ActionView:
        request = self.requests[request_id]
        assert request["status"] == "pending_approval"  # noqa: S101 - test helper
        request["status"] = "approved"
        return await self._advance(request)

    async def reject(self, request_id: uuid.UUID) -> ActionView:
        request = self.requests[request_id]
        request["status"] = "rejected"
        return await self._advance(request)

    async def decline(self, request_id: uuid.UUID) -> ActionView:
        request = self.requests.get(request_id)
        if request is None or request["status"] != "proposed":
            return ActionView(request_id, "unknown", "unknown", "refused", "Not waiting.")
        request["status"] = "cancelled"
        return await self._advance(request)

    async def overview(self) -> list[ActionView]:
        return [self._view(request) for request in self.requests.values()]

    async def _advance(self, request: dict[str, Any]) -> ActionView:
        progress = await self.runner.advance(
            self._context(),
            request["id"],
            request["action"],
            request["arguments"],
            request["status"],
        )
        if progress.stage in ("executed", "failed"):
            request["status"] = progress.stage
            request["result"] = progress.result
        return self._view(request)
