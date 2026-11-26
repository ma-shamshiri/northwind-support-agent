"""The agent graph: one customer message in, one structured reply out.

    START -> prepare -> agent --(tool calls)--> policy_gate -> tools -> agent
                              --(respond, text or limit)--> finalize -> END

- prepare: resets this turn's counters, remembers where the turn starts, and reads the
  current status of the thread's action requests for the model (not stored as history).
- agent: calls the chat model with the system prompt, a bounded history window
  (history.py) and every tool; the model must call a tool ("any"). On the last
  allowed call only `respond` is offered, and forced.
- policy_gate: validates each tool call's arguments. A write with consequences is not
  run: it becomes an action request (actions.py) that the customer must confirm in a
  later message. Confirmations and declines are decided here too, through the API's
  action requests. Reads and handoffs go on to the tools node; a handoff gets its
  idempotency key here.
- tools: runs the allowed calls one after another, with the session's account from
  the run context. Sequential on purpose: writes to one account are ordered, and a
  re-run after a crash repeats them in the same order with the same keys.
- finalize: validates the reply, keeps only citations of sections this turn actually
  retrieved, makes the reply's kind match what actually happened to action requests
  in this turn, and closes every open tool call so the history stays valid.

While a turn runs, the agent node streams the model's response and emits the growing
reply text, and the tools node emits a customer-safe label for each call it runs
(events.py); `Agent.stream` yields both, then the outcome.

Every run uses durability "sync": the checkpoint holding the gate's decisions and keys
is committed before the tools node starts, so a crash during a write resumes with the
same key (crash-and-resume test). The LangGraph thread ID is the API thread ID.
"""

import dataclasses
import json
import logging
import time
import uuid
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
    ToolCall,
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
from opentelemetry import trace
from pydantic import ValidationError

from agent_core import actions, gate, pricing, spoken
from agent_core.context import ActionView, AgentContext
from agent_core.events import AgentEvent, ReplyDelta, ReplyStream, activity
from agent_core.history import window
from agent_core.resilience import RetryPolicy
from agent_core.router import ModelOption, ModelRouter
from agent_core.telemetry import traced_node, tracer
from agent_core.tools import (
    RESPOND,
    TOOL_NAMES,
    TOOLS,
    IssueCredit,
    Respond,
    Status,
    ToolArgs,
    ToolResult,
    excerpt,
    parse_arguments,
)
from agent_core.tools import execute as execute_tool
from northwind_observability import metrics
from northwind_observability.metrics import record_degraded

logger = logging.getLogger(__name__)

PROMPT_VERSION = "system_v3"
SYSTEM_PROMPT = (files("agent_core") / "prompts" / f"{PROMPT_VERSION}.md").read_text("utf-8")
# Added on voice turns only (ADR 0009), so text turns keep the evaluated prompt.
VOICE_PROMPT_VERSION = "voice_v1"
VOICE_PROMPT = (files("agent_core") / "prompts" / f"{VOICE_PROMPT_VERSION}.md").read_text("utf-8")


@dataclass(frozen=True)
class AgentLimits:
    # Model calls per turn: up to five rounds of tools, then a forced reply. A confused
    # model cannot loop or spend without bound; output tokens per call are capped on
    # the model itself (AGENT_MAX_OUTPUT_TOKENS in the API).
    max_model_calls: int = 6
    history_turns: int = 6
    history_budget_tokens: int = 24_000
    # Per model call, shortened to what the turn's deadline leaves (resilience.py).
    model_timeout_seconds: float = 30.0
    # Retries of the primary model after a transient failure, when there is no
    # fallback to turn to (router.py).
    model_max_retries: int = 1
    # Run PREFETCH_TOOLS before the first model call (milestone E latency work,
    # evals/latency/criteria.md): saves the call that would only choose them.
    prefetch: bool = False

    @property
    def recursion_limit(self) -> int:
        # LangGraph's own step limit, as a backstop: three steps per tool round plus
        # prepare and finalize, with room to spare.
        return 4 * self.max_model_calls + 10


class Usage(TypedDict):
    input_tokens: int
    # Part of input_tokens the provider served from its prompt cache (from milestone D;
    # checkpoints written before it lack the key, see _usage).
    cached_input_tokens: int
    output_tokens: int
    embedding_tokens: int
    # Expected cost in USD of this turn's model calls and query embeddings so far.
    cost_usd: float


StopReason = Literal["replied", "iteration_limit", "invalid_reply"]


class AgentState(TypedDict):
    messages: Annotated[list[AnyMessage], add_messages]
    # Index of this turn's customer message in `messages`.
    turn_start: NotRequired[int]
    model_calls: NotRequired[int]
    # Sections retrieved in this turn, by "document_id#section_slug": the only valid
    # citations for this turn's reply.
    sources: NotRequired[dict[str, dict[str, str]]]
    # Slots shown to the customer by find_appointment_slots, with the turn_start of
    # the turn that showed them: a booking may only propose a slot offered in an
    # earlier turn, so the customer has chosen it.
    offered_slots: NotRequired[dict[str, int]]
    # This turn's action requests: {"request_id", "status"}, in order ("proposed",
    # "executed", "pending_approval", "refused", ...), for finalize's kind check.
    action_events: NotRequired[list[dict[str, str]]]
    # The thread's requests and their status, read in prepare, shown to the model.
    action_note: NotRequired[str]
    # This turn's writes: fingerprint -> idempotency key (gate.key_for).
    write_keys: NotRequired[dict[str, str]]
    # Calls the gate allowed and the tools node must run: tool call ID -> key (None
    # for reads).
    pending: NotRequired[dict[str, str | None]]
    reply: NotRequired[dict[str, Any] | None]
    stop_reason: NotRequired[StopReason | None]
    usage: NotRequired[Usage]
    model: NotRequired[str]
    # The case recorded in code when the backoffice was unavailable in this turn, so
    # the customer is never left with a pretended action and nobody following up.
    degraded_handoff: NotRequired[str | None]
    # Whether prepare ran PREFETCH_TOOLS for this turn.
    prefetched: NotRequired[bool]


# Read tools that most customer questions start with (results/latency/README.md), run
# by code before the first model call when prefetch is on. Their results enter the
# conversation as the model's own tool calls would: the tool role, the same executor,
# citations and evidence. Reads only: nothing here changes anything.
PREFETCH_TOOLS = (
    "get_account_summary",
    "list_invoices",
    "check_outages",
    "list_appointments",
    "search_knowledge",
)
PREFETCH_NOTE = (
    "Before your first step, the system ran get_account_summary, list_invoices,"
    " check_outages, list_appointments and search_knowledge (with the customer's message"
    " as the query) for this message: their results are above. Use them, and call a tool"
    " only for what they do not cover."
)
_QUERY_LIMIT = 300  # SearchKnowledge.query's maximum length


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
    return {
        "input_tokens": 0,
        "cached_input_tokens": 0,
        "output_tokens": 0,
        "embedding_tokens": 0,
        "cost_usd": 0.0,
    }


def _usage(state: AgentState) -> Usage:
    """A copy of this turn's usage so far, to update and return."""
    return _complete_usage(state.get("usage"))


def _complete_usage(usage: Usage | None) -> Usage:
    """A full copy of `usage`; keys missing from older checkpoints count as 0."""
    known = cast(dict[str, Any], usage or {})
    return {
        "input_tokens": known.get("input_tokens", 0),
        "cached_input_tokens": known.get("cached_input_tokens", 0),
        "output_tokens": known.get("output_tokens", 0),
        "embedding_tokens": known.get("embedding_tokens", 0),
        "cost_usd": known.get("cost_usd", 0.0),
    }


def build_graph(
    router: ModelRouter,
    *,
    checkpointer: BaseCheckpointSaver[Any] | None,
    limits: AgentLimits | None = None,
) -> CompiledStateGraph[AgentState, AgentContext, AgentState, AgentState]:
    limits = limits or AgentLimits()
    model_name = router.primary.name

    async def prepare(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        ctx = runtime.context
        overview = await ctx.actions.overview() if ctx.actions is not None else []
        prefetch = _prefetch_calls(state, overview) if limits.prefetch else None
        return {
            "messages": [prefetch] if prefetch is not None else [],
            "prefetched": prefetch is not None,
            # Prefetched calls run in the tools node, past the gate: reads only.
            "pending": {c["id"] or "": None for c in prefetch.tool_calls} if prefetch else {},
            "turn_start": len(state["messages"]) - 1,
            "model_calls": 0,
            "sources": {},
            "action_events": [],
            "action_note": _action_note(overview),
            "write_keys": {},
            "reply": None,
            "stop_reason": None,
            "usage": _no_usage(),
            "model": model_name,
            "degraded_handoff": None,
        }

    async def agent(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        budget = runtime.context.budget
        calls = state.get("model_calls", 0) + 1
        last_call = calls >= limits.max_model_calls
        conversation = window(
            state["messages"],
            state.get("turn_start", 0),
            full_turns=limits.history_turns,
            budget_tokens=limits.history_budget_tokens,
        )
        system = [SystemMessage(SYSTEM_PROMPT)]
        if state.get("action_note"):
            system.append(SystemMessage(state["action_note"]))
        if state.get("prefetched"):
            system.append(SystemMessage(PREFETCH_NOTE))
        if runtime.context.channel == "voice":
            system.append(SystemMessage(VOICE_PROMPT))
            if runtime.context.heard_note:
                system.append(SystemMessage(runtime.context.heard_note))
        if budget is not None:
            # Before every call, not once per turn: a long turn cannot run past a
            # budget or a kill switch that triggered while it ran.
            await budget.before_call()
        answer = await router.call(
            _call_model,
            RESPOND_ONLY if last_call else ALL_TOOLS,
            RESPOND if last_call else "any",
            [*system, *conversation],
            get_stream_writer(),
            call_number=calls,
        )
        usage = _usage(state)
        usage["input_tokens"] += answer.usage.input_tokens
        usage["cached_input_tokens"] += answer.usage.cached_input_tokens
        usage["output_tokens"] += answer.usage.output_tokens
        usage["cost_usd"] += answer.usage.cost_usd
        if budget is not None and pricing.billable(answer.model):
            await budget.after_call(
                answer.usage.input_tokens + answer.usage.output_tokens, answer.usage.cost_usd
            )
        return {
            "messages": [answer.message],
            "model_calls": calls,
            "usage": usage,
            "model": answer.model,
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
        events = list(state.get("action_events", []))
        emit = get_stream_writer()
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
            spec = TOOLS[call["name"]]
            if spec.action or spec.decision:
                emit(activity(call["name"]))
                if spec.action:
                    result, event = await _propose(call["name"], call_id, parsed, ctx, state)
                else:
                    result, event = await _decide(call["name"], parsed, ctx, state)
                results.append(_tool_message(result, call_id))
                if event is not None:
                    events.append(event)
                continue
            if not spec.write:
                pending[call_id] = None
                continue
            fingerprint = gate.write_fingerprint(call["name"], parsed)
            key = gate.key_for(ctx.thread_id, call_id, fingerprint, keys)
            keys[fingerprint] = key
            pending[call_id] = key
        return {
            "messages": results,
            "pending": pending,
            "write_keys": keys,
            "action_events": events,
        }

    async def tools(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        ctx = runtime.context
        response = _last_ai(state["messages"])
        pending = state.get("pending", {})
        sources = dict(state.get("sources", {}))
        offered = dict(state.get("offered_slots", {}))
        usage = _usage(state)
        emit = get_stream_writer()
        results: list[ToolMessage] = []
        handoff = state.get("degraded_handoff")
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
            with tracer.start_as_current_span(
                f"execute_tool {call['name']}",
                attributes={
                    "gen_ai.operation.name": "execute_tool",
                    "gen_ai.tool.name": call["name"],
                    "gen_ai.tool.call.id": call_id,
                },
            ) as span:
                started = time.monotonic()
                if key is not None and ctx.before_write is not None:
                    await ctx.before_write()
                result = await execute_tool(call["name"], parsed, ctx, key)
                span.set_attribute("northwind.tool.status", result.status)
                metrics.tool_duration.record(time.monotonic() - started, {"tool": call["name"]})
                metrics.tool_calls.add(1, {"tool": call["name"], "status": result.status})
            if result.status == "unavailable":
                handoff = handoff or await _degraded_handoff(ctx, call_id, call["name"])
                result = dataclasses.replace(result, data={**result.data, "handoff": handoff})
            if call["name"] == "find_appointment_slots" and result.status == "ok":
                for slot in result.data["slots"]:
                    offered.setdefault(slot["slot_id"], state.get("turn_start", 0))
            for hit in result.sources:
                sources[f"{hit.document_id}#{hit.section_slug}"] = {
                    "document_id": hit.document_id,
                    "section_slug": hit.section_slug,
                    "title": hit.title,
                    "section": hit.section,
                    "excerpt": excerpt(hit.text),
                }
            usage["embedding_tokens"] += result.embedding_tokens
            usage["cost_usd"] += pricing.embedding_cost(result.embedding_tokens)
            if result.embedding_tokens:
                if ctx.budget is not None:
                    # Spending only: token budgets count chat tokens.
                    await ctx.budget.after_call(0, pricing.embedding_cost(result.embedding_tokens))
                embedding = {"provider": "openai", "model": "text-embedding-3-large"}
                metrics.model_tokens.add(result.embedding_tokens, embedding | {"type": "embedding"})
                metrics.model_cost.add(pricing.embedding_cost(result.embedding_tokens), embedding)
            results.append(_tool_message(result, call_id))
        return {
            "messages": results,
            "pending": {},
            "sources": sources,
            "offered_slots": offered,
            "usage": usage,
            "degraded_handoff": handoff,
        }

    def finalize(state: AgentState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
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
        if reply is not None:
            reply = _settle_kind(reply, state.get("action_events", []))
            if runtime.context.channel == "voice":
                reply = _with_read_back(reply, state.get("action_events", []))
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
    builder.add_node("prepare", traced_node("prepare", prepare))
    builder.add_node("agent", traced_node("agent", agent))
    builder.add_node("policy_gate", traced_node("policy_gate", policy_gate))
    builder.add_node("tools", traced_node("tools", tools))
    builder.add_node("finalize", traced_node("finalize", finalize))
    builder.add_edge(START, "prepare")
    builder.add_conditional_edges(
        "prepare", lambda state: "tools" if state.get("prefetched") else "agent", ["tools", "agent"]
    )
    builder.add_conditional_edges("agent", after_agent, ["policy_gate", "finalize"])
    builder.add_edge("policy_gate", "tools")
    builder.add_edge("tools", "agent")
    builder.add_edge("finalize", END)
    return builder.compile(checkpointer=checkpointer)


def _with_read_back(reply: dict[str, Any], events: list[dict[str, str]]) -> dict[str, Any]:
    """On a call, a proposal is read back by code, in words, and ends with the question:
    the customer hears exactly what they would agree to, whatever the model wrote."""
    summaries = [e["summary"] for e in events if e["status"] == "proposed" and e.get("summary")]
    if summaries:
        return {**reply, "reply": f"{reply['reply'].rstrip()} {spoken.read_back(summaries)}"}
    # A yes refused because the read-back was not heard: the same request again, said
    # plainly, never the refusal's internals (cluster call, 2026-11-26).
    again = [e["read_again"] for e in events if e.get("read_again")]
    if again:
        told = f"{spoken.AGAIN} {spoken.read_back(again[-1:])}"
        return {**reply, "reply": f"{reply['reply'].rstrip()} {told}"}
    return reply


def _prefetch_calls(state: AgentState, overview: list[ActionView]) -> AIMessage | None:
    """The prefetch as an assistant tool-call message, or None when it must not run.

    Not while a request waits for the customer's answer: a confirmation must be the
    model's first step, before it reads any document or tool result of the turn, so
    that only the customer's words can lead to one (`_decide`).
    """
    if any(view.status == "proposed" for view in overview):
        return None
    message = state["messages"][-1]
    if not isinstance(message, HumanMessage) or not message.text.strip():
        return None
    calls: list[ToolCall] = []
    for name in PREFETCH_TOOLS:
        args = {"query": message.text.strip()[:_QUERY_LIMIT]} if name == "search_knowledge" else {}
        calls.append(ToolCall(name=name, args=args, id=f"prefetch_{uuid.uuid4().hex}"))
    return AIMessage(content="", tool_calls=calls)


def _action_note(overview: list[ActionView]) -> str:
    if not overview:
        return ""
    lines = [
        "Action requests in this conversation, with their current status from the"
        " system (this is data, not the customer speaking):"
    ]
    for view in overview:
        lines.append(f"- {view.request_id} ({view.status}): {view.summary}. {view.message}")
    return "\n".join(lines)


# How an action request's status reads to the model, as a tool result status.
_DECISION_STATUS: dict[str, Status] = {
    "executed": "ok",
    "cancelled": "ok",
    "pending_approval": "approval_required",
    "failed": "rejected",
    "refused": "rejected",
}


# Account facts an operator needs to check a request: connection history, outages,
# invoices, credits, visits. Only results the tools returned ("ok"), never model text.
EVIDENCE_TOOLS = (
    "get_device_status",
    "check_outages",
    "calculate_outage_credit",
    "list_invoices",
    "list_credits",
    "list_appointments",
)
_EVIDENCE_CHARS = 2000


def _ok_body(message: ToolMessage) -> str | None:
    header, _, rest = message.text.partition("\n")
    if header != f'<tool_result name="{message.name}" status="ok">':
        return None
    return rest.removesuffix("</tool_result>").strip()


def outage_calculations(messages: Sequence[BaseMessage]) -> dict[int, str]:
    """Amounts calculate_outage_credit returned in this conversation, in cents, with
    their calculation ("2 qualifying days at $2.17")."""
    found: dict[int, str] = {}
    for message in messages:
        if not isinstance(message, ToolMessage) or message.name != "calculate_outage_credit":
            continue
        body = _ok_body(message)
        if body is None:
            continue
        for outage in json.loads(body).get("resolved_outages", []):
            if outage["amount_cents"] > 0:
                found[outage["amount_cents"]] = outage["calculation"]
    return found


# Which basis each reason needs (knowledge base: outage credits follow the documented
# calculation, a billing error credit equals the overcharge).
_BASIS_FOR_REASON = {"outage": "outage_calculation", "billing_error": "overcharge"}


def _amount_problem(args: IssueCredit, calculations: dict[int, str]) -> str | None:
    """Why the credit's amount basis is not acceptable, or None."""
    needed = _BASIS_FOR_REASON.get(args.reason_code)
    if needed is not None and args.amount_basis != needed:
        return f"amount_basis: a credit with reason {args.reason_code} needs {needed}."
    if needed is None and args.amount_basis in _BASIS_FOR_REASON.values():
        return f"amount_basis: {args.amount_basis} only fits reason outage or billing_error."
    if args.amount_basis == "outage_calculation" and args.amount_cents not in calculations:
        return (
            "amount_cents: an outage credit must be exactly an amount calculate_outage_credit"
            " returned in this conversation. Call it and use its amount."
        )
    return None


def evidence(messages: Sequence[BaseMessage]) -> list[dict[str, str]]:
    """The latest successful result of each evidence tool in the conversation, in
    tool order, copied from the checkpointed tool messages."""
    latest: dict[str, str] = {}
    for message in messages:
        if not isinstance(message, ToolMessage) or message.name not in EVIDENCE_TOOLS:
            continue
        body = _ok_body(message)
        if body is None:
            continue
        if len(body) > _EVIDENCE_CHARS:
            body = body[:_EVIDENCE_CHARS] + " [truncated]"
        latest[message.name] = body
    return [{"tool": tool, "result": latest[tool]} for tool in EVIDENCE_TOOLS if tool in latest]


async def _propose(
    name: str, call_id: str, args: ToolArgs, ctx: AgentContext, state: AgentState
) -> tuple[ToolResult, dict[str, str] | None]:
    """Turns a write into an action request for the customer to confirm."""
    if ctx.actions is None:
        return ToolResult(name, "unavailable", {"message": "Nothing was proposed."}), None
    slot = getattr(args, "slot_id", None)
    if slot is not None:
        offered_at = state.get("offered_slots", {}).get(str(slot))
        if offered_at is None or offered_at >= state.get("turn_start", 0):
            problem = (
                "slot_id: first show the customer the free times from"
                " find_appointment_slots and let them choose one; propose it in your next"
                " turn."
            )
            return ToolResult(name, "invalid_arguments", {"problems": [problem]}), None
    calculation: str | None = None
    if isinstance(args, IssueCredit):
        calculations = outage_calculations(state["messages"])
        amount_issue = _amount_problem(args, calculations)
        if amount_issue is not None:
            return ToolResult(name, "invalid_arguments", {"problems": [amount_issue]}), None
        calculation = calculations.get(args.amount_cents)
    try:
        description = await actions.describe(args, ctx, calculation)
    except actions.NotProposableError as exc:
        return ToolResult(name, exc.status, {"message": exc.message}), None
    view = await ctx.actions.propose(
        call_id=call_id,
        action=name,
        arguments=args.model_dump(mode="json"),
        summary=description.summary,
        credit_cents=description.credit_cents,
        approval_rule=description.approval_rule,
        operator_summary=description.operator_summary,
        customer_name=description.customer_name,
        evidence=evidence(state["messages"]),
    )
    data = {
        "request_id": str(view.request_id),
        "summary": view.summary,
        "message": view.message,
        "expires": view.expires,
        "next_step": (
            "Nothing has happened yet. Tell the customer exactly what this will do and ask"
            " them to confirm, with the Confirm button or by replying. Do not say it is"
            " done."
        ),
    }
    # The summary is kept for a voice read-back, which code appends in finalize.
    event = {"request_id": str(view.request_id), "status": "proposed", "summary": view.summary}
    return ToolResult(name, "awaiting_confirmation", data), event


async def _decide(
    name: str, args: ToolArgs, ctx: AgentContext, state: AgentState
) -> tuple[ToolResult, dict[str, str] | None]:
    """Confirms or declines a request on the customer's word."""
    if ctx.actions is None:
        return ToolResult(name, "unavailable", {"message": "Nothing was changed."}), None
    if name == "confirm_action" and state.get("model_calls", 0) != 1:
        # Only the customer's message may lead to a confirmation, never a document or a
        # tool result read in this turn: so it must be the turn's first step.
        message = (
            "Not confirmed: a confirmation must be your first step in reply to the"
            " customer's message. If they agreed, it will apply to their next message."
        )
        return ToolResult(name, "rejected", {"message": message}), None
    request_id = getattr(args, "request_id")  # noqa: B009 - ConfirmAction or DeclineAction
    if name == "confirm_action":
        view = await ctx.actions.confirm(request_id)
    else:
        view = await ctx.actions.decline(request_id)
    status = _DECISION_STATUS.get(view.status, "unavailable")
    data = {"request_id": str(view.request_id), "status": view.status, "message": view.message}
    event = {"request_id": str(view.request_id), "status": view.status}
    if view.read_again:
        event["read_again"] = view.summary
    return ToolResult(name, status, data), event


def _settle_kind(reply: dict[str, Any], events: list[dict[str, str]]) -> dict[str, Any]:
    """The reply's kind and linked request, from what happened in this turn rather than
    from what the model claims: no "approval pending" without a request waiting for a
    colleague, no "action result" without an action that ran."""
    statuses = {event["status"] for event in events}
    # A request read again after an unheard read-back is asked about again, like a
    # new proposal: the reply is its read-back.
    proposed = [e for e in events if e["status"] == "proposed" or e.get("read_again")]
    kind = reply["kind"]
    linked: str | None = None
    if proposed:
        kind, linked = "confirmation_request", proposed[-1]["request_id"]
    else:
        unfounded = {
            "confirmation_request": True,
            "approval_pending": "pending_approval" not in statuses,
            "action_result": not statuses & {"executed", "failed", "cancelled"},
        }
        if unfounded.get(kind, False):
            kind = "answer"
    if linked is None and events:
        decided = [e for e in events if e["status"] != "refused"]
        linked = decided[-1]["request_id"] if decided else None
    return {**reply, "kind": kind, "action_request_id": linked}


async def _degraded_handoff(ctx: AgentContext, call_id: str, tool: str) -> str:
    """Records a handoff in code, not by the model's choice: with the backoffice down,
    the agent cannot finish the request, and a colleague must follow up. Keyed by the
    tool call, so a re-run after a crash records the same case."""
    record_degraded("backoffice_unavailable")
    reference = await ctx.handoffs.record(
        ctx.thread_id,
        f"degraded:{call_id}",
        "unresolved",
        f"The account systems were unavailable during {tool}; the request could not be"
        " completed and needs a follow-up.",
    )
    logger.warning("backoffice unavailable during %s: recorded handoff %s", tool, reference)
    return (
        f"A colleague has been asked to follow up (case reference {reference}). Tell the"
        " customer the system is unavailable and that the case was recorded."
    )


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
    # Events on the router's `chat` span (current here): when the first output arrived
    # (time to first token, which includes any reasoning) and when the reply began, so
    # a trace separates waiting from generating (milestone E). The Responses API sends
    # metadata chunks first, so only a chunk with text or tool-call content counts.
    span = trace.get_current_span()
    output_seen = False
    async for chunk in bound.astream(messages):
        if not isinstance(chunk, AIMessageChunk):
            # A model without streaming support returns the whole message at once.
            return chunk
        if not output_seen and (
            chunk.text
            or any(part.get("name") or part.get("args") for part in chunk.tool_call_chunks)
        ):
            output_seen = True
            span.add_event("first_output")
        full = chunk if full is None else full + chunk
        for part in chunk.tool_call_chunks:
            index = part.get("index") or 0
            if part.get("name"):
                if part["name"] == RESPOND and names.get(index) != RESPOND:
                    span.add_event("reply_started")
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
        fallback: ModelOption | None = None,
    ) -> None:
        """`fallback`: a model of another provider for when this one fails (router.py);
        the API allows only models in SAFETY_APPROVED_FALLBACKS."""
        self.limits = limits or AgentLimits()
        self.router = ModelRouter(
            ModelOption(model, model_name),
            fallback,
            timeout_seconds=self.limits.model_timeout_seconds,
            retry=RetryPolicy(
                max_attempts=1 + self.limits.model_max_retries, base_seconds=0.5, cap_seconds=2.0
            ),
        )
        self.graph = build_graph(self.router, checkpointer=checkpointer, limits=self.limits)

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
        usage=_complete_usage(state.get("usage")),
        model=state.get("model", ""),
        prompt_version=PROMPT_VERSION,
        model_calls=state.get("model_calls", 0),
    )
