"""The agent graph: one customer message in, one structured reply out.

    START -> prepare -> agent --(tool calls)--> policy_gate -> tools -> agent
                              --(respond, text or limit)--> finalize -> END

- prepare: resets this turn's counters and remembers where the turn starts.
- agent: calls the chat model with the system prompt, a bounded history window
  (history.py) and every tool; the model must call a tool ("any"). On the last
  allowed call only `respond` is offered, and forced.
- policy_gate: validates each tool call's arguments, applies the policy in code
  (gate.review) and assigns each allowed write its idempotency key. Blocked and
  invalid calls get their result here and never reach the tools node. Milestone 7
  adds the approval interrupt in this node.
- tools: runs the allowed calls one after another, with the session's account from
  the run context. Sequential on purpose: writes to one account are ordered, and a
  re-run after a crash repeats them in the same order with the same keys.
- finalize: validates the reply, keeps only citations of sections this turn actually
  retrieved, and closes every open tool call so the history stays valid.

While a turn runs, the agent node streams the model's response and emits the growing
reply text, and the tools node emits a customer-safe label for each call it runs
(events.py); `Agent.stream` yields both, then the outcome.

Every run uses durability "sync": the checkpoint holding the gate's decisions and keys
is committed before the tools node starts, so a crash during a write resumes with the
same key (crash-and-resume test). The LangGraph thread ID is the API thread ID.
"""

import logging
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from importlib.resources import files
from typing import Annotated, Any, Literal, NotRequired, TypedDict, cast

from langchain_core.language_models import LanguageModelInput
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import (
    AIMessage,
    AIMessageChunk,
    AnyMessage,
    BaseMessage,
    HumanMessage,
    SystemMessage,
    ToolMessage,
    message_chunk_to_message,
)
from langchain_core.runnables import Runnable, RunnableConfig
from langchain_core.utils.function_calling import convert_to_openai_tool
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.graph.message import add_messages
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import StreamWriter
from pydantic import ValidationError

from agent_core import gate
from agent_core.context import AgentContext
from agent_core.events import AgentEvent, ReplyDelta, ReplyStream, activity
from agent_core.history import window
from agent_core.tools import (
    RESPOND,
    TOOL_NAMES,
    TOOLS,
    IssueCredit,
    Respond,
    ToolResult,
    excerpt,
    parse_arguments,
)
from agent_core.tools import execute as execute_tool

logger = logging.getLogger(__name__)

PROMPT_VERSION = "system_v1"
SYSTEM_PROMPT = (files("agent_core") / "prompts" / f"{PROMPT_VERSION}.md").read_text("utf-8")


@dataclass(frozen=True)
class AgentLimits:
    # Model calls per turn: up to five rounds of tools, then a forced reply. A confused
    # model cannot loop or spend without bound; output tokens per call are capped on
    # the model itself (AGENT_MAX_OUTPUT_TOKENS in the API).
    max_model_calls: int = 6
    history_turns: int = 6
    history_budget_tokens: int = 24_000

    @property
    def recursion_limit(self) -> int:
        # LangGraph's own step limit, as a backstop: three steps per tool round plus
        # prepare and finalize, with room to spare.
        return 4 * self.max_model_calls + 10


class Usage(TypedDict):
    input_tokens: int
    output_tokens: int
    embedding_tokens: int


StopReason = Literal["replied", "iteration_limit", "invalid_reply"]


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    # Index of this turn's customer message in `messages`.
    turn_start: NotRequired[int]
    model_calls: NotRequired[int]
    # Sections retrieved in this turn, by "document_id#section_slug": the only valid
    # citations for this turn's reply.
    sources: NotRequired[dict[str, dict[str, str]]]
    # Credits issued in this thread, for the combined-credit rule, and the keys
    # already counted, so a replayed write is never counted twice.
    thread_credits_cents: NotRequired[int]
    credited_keys: NotRequired[list[str]]
    # This turn's writes: fingerprint -> idempotency key (gate.key_for).
    write_keys: NotRequired[dict[str, str]]
    # Calls the gate allowed and the tools node must run: tool call ID -> key (None
    # for reads).
    pending: NotRequired[dict[str, str | None]]
    reply: NotRequired[dict[str, Any] | None]
    stop_reason: NotRequired[StopReason | None]
    usage: NotRequired[Usage]
    model: NotRequired[str]


def _tool_definition(name: str, schema: type[Any]) -> dict[str, Any]:
    definition = convert_to_openai_tool(schema)
    definition["function"]["name"] = name
    return definition


ALL_TOOLS = [_tool_definition(name, schema) for schema, name in TOOL_NAMES.items()]
RESPOND_ONLY = [_tool_definition(RESPOND, Respond)]


def _last_ai(messages: Sequence[BaseMessage]) -> AIMessage:
    for message in reversed(messages):
        if isinstance(message, AIMessage):
            return message
    raise ValueError("no model message in this turn")


def _tool_message(result: ToolResult, call_id: str) -> ToolMessage:
    return ToolMessage(
        content=result.render(),
        tool_call_id=call_id,
        name=result.name,
        status="error" if result.status == "invalid_arguments" else "success",
    )


def _no_usage() -> Usage:
    return {"input_tokens": 0, "output_tokens": 0, "embedding_tokens": 0}


def _usage(state: AgentState) -> Usage:
    """A copy of this turn's usage so far, to update and return."""
    usage = state.get("usage") or _no_usage()
    return {
        "input_tokens": usage["input_tokens"],
        "output_tokens": usage["output_tokens"],
        "embedding_tokens": usage["embedding_tokens"],
    }


def build_graph(
    model: BaseChatModel,
    *,
    model_name: str,
    checkpointer: BaseCheckpointSaver[Any] | None,
    limits: AgentLimits | None = None,
) -> CompiledStateGraph[AgentState, AgentContext, AgentState, AgentState]:
    limits = limits or AgentLimits()

    def prepare(state: AgentState) -> dict[str, Any]:
        return {
            "turn_start": len(state["messages"]) - 1,
            "model_calls": 0,
            "sources": {},
            "write_keys": {},
            "pending": {},
            "reply": None,
            "stop_reason": None,
            "usage": _no_usage(),
            "model": model_name,
        }

    async def agent(state: AgentState) -> dict[str, Any]:
        calls = state.get("model_calls", 0) + 1
        last_call = calls >= limits.max_model_calls
        bound = model.bind_tools(
            RESPOND_ONLY if last_call else ALL_TOOLS,
            tool_choice=RESPOND if last_call else "any",
        )
        conversation = window(
            state["messages"],
            state.get("turn_start", 0),
            full_turns=limits.history_turns,
            budget_tokens=limits.history_budget_tokens,
        )
        response = await _call_model(
            bound, [SystemMessage(SYSTEM_PROMPT), *conversation], get_stream_writer()
        )
        usage = _usage(state)
        if response.usage_metadata:
            usage["input_tokens"] += response.usage_metadata["input_tokens"]
            usage["output_tokens"] += response.usage_metadata["output_tokens"]
        return {
            "messages": [response],
            "model_calls": calls,
            "usage": usage,
            "model": response.response_metadata.get("model_name") or model_name,
        }

    def after_agent(state: AgentState) -> Literal["policy_gate", "finalize"]:
        response = _last_ai(state["messages"])
        if not response.tool_calls and not response.invalid_tool_calls:
            return "finalize"
        if any(call["name"] == RESPOND for call in response.tool_calls):
            return "finalize"
        if state.get("model_calls", 0) >= limits.max_model_calls:
            # The forced reply was ignored: stop rather than run more tools.
            return "finalize"
        return "policy_gate"

    async def policy_gate(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        ctx = runtime.context
        response = _last_ai(state["messages"])
        results: list[ToolMessage] = []
        pending: dict[str, str | None] = {}
        keys = dict(state.get("write_keys", {}))
        # Credits allowed earlier in this same batch count towards the combined rule,
        # so two $6 credits requested together cannot pass as two separate ones.
        planned = state.get("thread_credits_cents", 0)
        for bad in response.invalid_tool_calls:
            invalid = ToolResult(
                bad.get("name") or "unknown",
                "invalid_arguments",
                {"problems": ["arguments are not valid JSON"]},
            )
            results.append(_tool_message(invalid, bad.get("id") or ""))
        for call in response.tool_calls:
            call_id = call["id"] or ""
            parsed = parse_arguments(call["name"], call["args"])
            if isinstance(parsed, ToolResult):
                results.append(_tool_message(parsed, call_id))
                continue
            fingerprint = gate.write_fingerprint(call["name"], parsed)
            retry = fingerprint in keys
            blocked = await gate.review(call["name"], parsed, ctx, planned)
            if blocked is not None:
                results.append(_tool_message(blocked, call_id))
                continue
            if not TOOLS[call["name"]].write:
                pending[call_id] = None
                continue
            key = gate.key_for(ctx.thread_id, call_id, fingerprint, keys)
            keys[fingerprint] = key
            pending[call_id] = key
            if isinstance(parsed, IssueCredit) and not retry:
                planned += parsed.amount_cents
        return {"messages": results, "pending": pending, "write_keys": keys}

    async def tools(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        ctx = runtime.context
        response = _last_ai(state["messages"])
        pending = state.get("pending", {})
        sources = dict(state.get("sources", {}))
        credited = state.get("thread_credits_cents", 0)
        counted = list(state.get("credited_keys", []))
        usage = _usage(state)
        emit = get_stream_writer()
        results: list[ToolMessage] = []
        for call in response.tool_calls:
            call_id = call["id"] or ""
            if call_id not in pending:
                continue
            parsed = parse_arguments(call["name"], call["args"])
            if isinstance(parsed, ToolResult):  # unreachable: the gate parsed it
                results.append(_tool_message(parsed, call_id))
                continue
            emit(activity(call["name"]))
            key = pending[call_id]
            if key is not None and ctx.before_write is not None:
                await ctx.before_write()
            result = await execute_tool(call["name"], parsed, ctx, key)
            if result.credited_cents and key is not None and key not in counted:
                credited += result.credited_cents
                counted.append(key)
            for hit in result.sources:
                sources[f"{hit.document_id}#{hit.section_slug}"] = {
                    "document_id": hit.document_id,
                    "section_slug": hit.section_slug,
                    "title": hit.title,
                    "section": hit.section,
                    "excerpt": excerpt(hit.text),
                }
            usage["embedding_tokens"] += result.embedding_tokens
            results.append(_tool_message(result, call_id))
        return {
            "messages": results,
            "pending": {},
            "sources": sources,
            "thread_credits_cents": credited,
            "credited_keys": counted,
            "usage": usage,
        }

    def finalize(state: AgentState) -> dict[str, Any]:
        response = _last_ai(state["messages"])
        answered = {m.tool_call_id for m in state["messages"] if isinstance(m, ToolMessage)}
        closing: list[ToolMessage] = []
        reply: dict[str, Any] | None = None
        stop: StopReason
        respond_call = next((c for c in response.tool_calls if c["name"] == RESPOND), None)
        if respond_call is not None:
            try:
                parsed = Respond.model_validate(respond_call["args"])
                reply = _reply(parsed, state.get("sources", {}))
                stop = "replied"
            except ValidationError:
                logger.warning("model sent an invalid reply")
                stop = "invalid_reply"
        elif not response.tool_calls and response.text:
            # A model that answers in plain text despite the instructions: keep the
            # text, but it carries no citations.
            reply = {"reply": response.text, "kind": "answer", "citations": []}
            stop = "replied"
        else:
            stop = "iteration_limit"
        for call in response.tool_calls:
            if call["id"] and call["id"] not in answered:
                note = (
                    "Delivered to the customer."
                    if call["name"] == RESPOND
                    else "Not run: the turn ended."
                )
                closing.append(
                    ToolMessage(content=note, tool_call_id=call["id"], name=call["name"])
                )
        for bad in response.invalid_tool_calls:
            if bad.get("id") and bad["id"] not in answered:
                closing.append(
                    ToolMessage(content="Not run: the turn ended.", tool_call_id=bad["id"])
                )
        return {"messages": closing, "reply": reply, "stop_reason": stop}

    builder = StateGraph(AgentState, context_schema=AgentContext)
    builder.add_node("prepare", prepare)
    builder.add_node("agent", agent)
    builder.add_node("policy_gate", policy_gate)
    builder.add_node("tools", tools)
    builder.add_node("finalize", finalize)
    builder.add_edge(START, "prepare")
    builder.add_edge("prepare", "agent")
    builder.add_conditional_edges("agent", after_agent, ["policy_gate", "finalize"])
    builder.add_edge("policy_gate", "tools")
    builder.add_edge("tools", "agent")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)


async def _call_model(
    bound: Runnable[LanguageModelInput, AIMessage],
    messages: list[BaseMessage],
    emit: StreamWriter,
) -> AIMessage:
    """Streams one model call and returns the complete response, as `ainvoke` would.

    While a `respond` call's arguments arrive, the growing reply text is emitted as
    ReplyDelta events. Plain text content is not streamed: whether it becomes the
    reply is only known at the end, so it reaches the customer with the final reply.
    """
    full: AIMessageChunk | None = None
    names: dict[int, str] = {}
    arguments: dict[int, str] = {}
    replies: dict[int, ReplyStream] = {}
    async for chunk in bound.astream(messages):
        if not isinstance(chunk, AIMessageChunk):
            # A model without streaming support returns the whole message at once.
            return chunk
        full = chunk if full is None else full + chunk
        for part in chunk.tool_call_chunks:
            index = part.get("index") or 0
            if part.get("name"):
                names[index] = part["name"] or ""
            arguments[index] = arguments.get(index, "") + (part.get("args") or "")
            if names.get(index) == RESPOND:
                delta = replies.setdefault(index, ReplyStream()).feed(arguments[index])
                if delta:
                    emit(ReplyDelta(delta))
    if full is None:
        raise ValueError("the model returned no response")
    return cast(AIMessage, message_chunk_to_message(full))


def _reply(parsed: Respond, sources: dict[str, dict[str, str]]) -> dict[str, Any]:
    """The reply with citations limited to sections retrieved in this turn: a model
    cannot cite a section it never saw."""
    citations: list[dict[str, str]] = []
    for citation in parsed.citations:
        source = sources.get(f"{citation.document_id}#{citation.section_slug}")
        if source is None:
            logger.info("dropped a citation of a section not retrieved in this turn")
        elif source not in citations:
            citations.append(source)
    return {"reply": parsed.reply, "kind": parsed.kind, "citations": citations}


@dataclass(frozen=True)
class TurnOutcome:
    """What the API stores for one turn."""

    reply: dict[str, Any] | None
    stop_reason: StopReason
    usage: Usage
    model: str
    prompt_version: str
    model_calls: int


class Agent:
    """Runs turns of the graph for one model and checkpointer."""

    def __init__(
        self,
        model: BaseChatModel,
        *,
        model_name: str,
        checkpointer: BaseCheckpointSaver[Any] | None,
        limits: AgentLimits | None = None,
    ) -> None:
        self.limits = limits or AgentLimits()
        self.graph = build_graph(
            model, model_name=model_name, checkpointer=checkpointer, limits=self.limits
        )

    def _config(self, ctx: AgentContext) -> RunnableConfig:
        return {
            "configurable": {"thread_id": str(ctx.thread_id)},
            "recursion_limit": self.limits.recursion_limit,
        }

    async def stream(
        self, ctx: AgentContext, text: str | None, message_id: str | None = None
    ) -> AsyncIterator[AgentEvent | TurnOutcome]:
        """Runs a turn for `text`, or finishes the unfinished run when `text` is None.

        Yields ToolActivity and ReplyDelta events as they happen, then the TurnOutcome
        last. Checkpointing is the same as for `run`. `message_id` (the API's message
        ID) is kept on the customer message in the checkpoint, so a later process can
        tell which message the checkpointed run belongs to (`turn_message_id`).
        """
        graph_input: AgentState | None = (
            None if text is None else {"messages": [HumanMessage(content=text, id=message_id)]}
        )
        final: dict[str, Any] = {}
        async for part in self.graph.astream(
            graph_input,
            self._config(ctx),
            context=ctx,
            durability="sync",
            stream_mode=["custom", "values"],
            version="v2",
        ):
            if part["type"] == "custom":
                yield cast(AgentEvent, part["data"])
            elif part["type"] == "values":
                final = cast(dict[str, Any], part["data"])
        yield _outcome(cast(AgentState, final))

    async def run(self, ctx: AgentContext, text: str) -> TurnOutcome:
        return await _last(self.stream(ctx, text))

    async def unfinished(self, ctx: AgentContext) -> bool:
        """True if an earlier run of this thread stopped mid-turn (crash or timeout)."""
        snapshot = await self.graph.aget_state(self._config(ctx))
        return bool(snapshot.next)

    async def turn_message_id(self, ctx: AgentContext) -> str | None:
        """The ID of the customer message the latest checkpointed run answers, finished
        or not. None if the thread has no run yet."""
        snapshot = await self.graph.aget_state(self._config(ctx))
        messages: list[BaseMessage] = snapshot.values.get("messages", [])
        start = snapshot.values.get("turn_start")
        if start is None or "prepare" in snapshot.next:
            # The run stopped before `prepare` set turn_start (which still points at
            # the previous turn): the newest customer message is the run's.
            start = max(
                (i for i, m in enumerate(messages) if isinstance(m, HumanMessage)), default=None
            )
        if start is None or start >= len(messages):
            return None
        return messages[start].id

    async def finished(self, ctx: AgentContext) -> TurnOutcome:
        """The outcome of the latest run, which completed: for a process that died after
        the run ended but before the API stored its reply."""
        snapshot = await self.graph.aget_state(self._config(ctx))
        return _outcome(cast(AgentState, snapshot.values))

    async def resume(self, ctx: AgentContext) -> TurnOutcome:
        """Finishes the unfinished run from its last checkpoint. Pending writes run with
        the keys assigned before the interruption, so nothing happens twice."""
        return await _last(self.stream(ctx, None))


async def _last(items: AsyncIterator[AgentEvent | TurnOutcome]) -> TurnOutcome:
    async for item in items:
        if isinstance(item, TurnOutcome):
            return item
    raise RuntimeError("the turn ended without an outcome")


def _outcome(state: AgentState) -> TurnOutcome:
    return TurnOutcome(
        reply=state.get("reply"),
        stop_reason=state.get("stop_reason") or "iteration_limit",
        usage=state.get("usage") or _no_usage(),
        model=state.get("model", ""),
        prompt_version=PROMPT_VERSION,
        model_calls=state.get("model_calls", 0),
    )
