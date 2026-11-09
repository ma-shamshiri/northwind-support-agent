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
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Any, cast

from langchain_core.callbacks import AsyncCallbackManagerForLLMRun, CallbackManagerForLLMRun
from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import AIMessage, AIMessageChunk, BaseMessage, ToolCall, ToolCallChunk
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult
from langchain_core.runnables import Runnable
from pydantic import Field, PrivateAttr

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
        message.usage_metadata = {
            "input_tokens": input_tokens,
            "output_tokens": OUTPUT_TOKENS,
            "total_tokens": input_tokens + OUTPUT_TOKENS,
        }
        message.response_metadata = {"model_name": "scripted"}
        return message
