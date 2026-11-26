"""Action requests on the agent side: summaries, the static policy, and the action graph.

A write with consequences (book, reschedule, cancel, credit, plan change) is never run
by the conversation graph. Its policy gate proposes it (`describe` writes the summary
the customer confirms), and each request then lives in a LangGraph thread of its own,
`action:<request_id>`, on the same checkpointer:

    START -> await_confirmation --(confirmed)--> execute -> END
                                 --(needs approval)--> await_approval --(approved)--> execute
                                 --(declined, expired, rejected)--> END

Each interrupt sits in a node that does nothing else, because LangGraph re-runs an
interrupted node from its start when it resumes: nothing before the `interrupt()` call
can happen twice. The write happens in `execute`, with the idempotency key
`uuid5(namespace, "action:<request_id>")`, so a resumed or retried execution sends the
same key and the backoffice replays its stored response instead of acting again.

Why a thread per request instead of an interrupt in the conversation graph: a
conversation keeps going while a request waits (possibly for hours), and plain input
on a thread paused on an interrupt starts the graph from START without resuming the
interrupt (LangGraph 1.2 docs, "Choose how to continue a thread"). ADR 0006.

The API's action_requests row is the source of truth for the decision; `advance`
reads the request's status and moves the graph to match it, so any process can call
it again after a crash and reach the same state.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Literal, NotRequired, TypedDict
from zoneinfo import ZoneInfo

from langchain_core.runnables import RunnableConfig
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime
from langgraph.types import Command, interrupt

from agent_core import timefmt
from agent_core.backoffice import BackofficeError
from agent_core.context import AgentContext
from agent_core.policy import review_credit, review_plan_change
from agent_core.tools import (
    BookAppointment,
    CancelAppointment,
    ChangePlan,
    IssueCredit,
    RescheduleAppointment,
    ToolArgs,
    ToolResult,
    parse_arguments,
)
from agent_core.tools import execute as execute_tool

logger = logging.getLogger(__name__)

# Fixed namespace for uuid5: the same request always gives the same key, and two
# different requests never share one (two identical $5 credits asked for separately
# are two credits).
_ACTION_KEY_NAMESPACE = uuid.UUID("3b8e6f2a-41c7-4d0e-9a55-7c1f0e2d9b64")


def action_key(request_id: uuid.UUID) -> str:
    return str(uuid.uuid5(_ACTION_KEY_NAMESPACE, f"action:{request_id}"))


def thread_id(request_id: uuid.UUID) -> str:
    """The action graph's LangGraph thread: never a conversation's thread ID."""
    return f"action:{request_id}"


# --- Proposals --------------------------------------------------------------------------


@dataclass(frozen=True)
class Description:
    # Addressed to the customer ("your invoice"): what they confirm.
    summary: str
    credit_cents: int | None
    # A rule that needs an operator whatever else happens (amount above the threshold,
    # a downgrade). The split-credit rule needs the account's other credits and is
    # applied by the API when the customer confirms.
    approval_rule: str | None
    # The same action for an operator, in the third person with the customer's name:
    # the operator may not read the conversation (credit-approval-process).
    operator_summary: str
    customer_name: str


class NotProposableError(Exception):
    """The arguments do not describe something that can be proposed; the message
    tells the model what to do instead."""

    def __init__(self, status: Literal["invalid_arguments", "unavailable"], message: str):
        super().__init__(message)
        self.status = status
        self.message = message


async def describe(
    args: ToolArgs, ctx: AgentContext, outage_calculation: str | None = None
) -> Description:
    """The customer's and the operator's summaries of a proposed action, from
    backoffice data in the account's local time. Raises NotProposableError for a slot,
    appointment, invoice or plan the customer does not have, and when the backoffice
    cannot be read. `outage_calculation` is code's calculation for an outage credit
    ("2 qualifying days at $2.17"), named in the summaries."""
    try:
        return await _describe(args, ctx, outage_calculation)
    except BackofficeError:
        raise NotProposableError(
            "unavailable", "The system is temporarily unavailable; nothing was proposed."
        ) from None


async def _describe(
    args: ToolArgs, ctx: AgentContext, outage_calculation: str | None
) -> Description:
    backoffice, account_id = ctx.backoffice, ctx.account_id
    account = await backoffice.account(account_id)
    name = account.customer_name
    if isinstance(args, IssueCredit):
        invoices = {i.id: i for i in await backoffice.invoices(account_id)}
        if args.invoice_id is None:
            # The current period began where the latest invoice's period ended.
            zone = ZoneInfo(account.service_area.timezone)
            start = max(
                (i.period_end for i in invoices.values()),
                default=datetime.now(zone).date().replace(day=1),
            )
            end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
            period = timefmt.period(start, end)
        else:
            invoice = invoices.get(args.invoice_id)
            if invoice is None:
                raise NotProposableError("invalid_arguments", "No such invoice on this account.")
            period = timefmt.period(invoice.period_start, invoice.period_end)
        decision = review_credit(args.amount_cents, 0)
        amount = f"${args.amount_cents / 100:.2f}"
        reason = args.reason_code.replace("_", " ")
        # How the amount was decided, said to both: never chosen silently (milestone C).
        if args.amount_basis == "outage_calculation":
            basis = theirs = outage_calculation or "the outage calculation"
        elif args.amount_basis == "overcharge":
            basis = theirs = "the amount overcharged"
        else:
            basis, theirs = "the amount you asked for", "the amount the customer asked for"
        # A credit is recorded against the billing period it compensates and appears
        # on the next invoice issued (credits-on-invoice), never on the period's own.
        return Description(
            f"A {amount} service credit for your {period} billing period, shown on your"
            f" next invoice (reason: {reason}; {basis})",
            args.amount_cents,
            decision.rule,
            f"{amount} service credit for {name} for the {period} billing period, shown on"
            f" the next invoice (reason: {reason}; {theirs})",
            name,
        )
    if isinstance(args, ChangePlan):
        plans = {plan.id: plan for plan in await backoffice.plans()}
        target = plans.get(args.to_plan_id)
        if target is None:
            raise NotProposableError("invalid_arguments", "No such plan; see list_plans.")
        plan = account.plan
        decision = review_plan_change(plan.monthly_price_cents, target.monthly_price_cents)
        change = (
            f"from {plan.name} (${plan.monthly_price_cents / 100:.2f} a month) to"
            f" {target.name} (${target.monthly_price_cents / 100:.2f} a month)"
        )
        return Description(
            f"Change your plan {change}",
            None,
            decision.rule,
            f"Plan change for {name} {change}",
            name,
        )
    zone = ZoneInfo(account.service_area.timezone)
    if isinstance(args, BookAppointment):
        window = await _slot_window(ctx, args.slot_id, zone)
        # The reason is the model's own words, written for the operator ("Customer
        # requested a technician"): the customer confirms, and on a call hears, only
        # the visit (cluster call, 2026-11-26).
        return Description(
            f"A technician visit on {window}",
            None,
            None,
            f"Technician visit for {name} on {window} ({args.reason})",
            name,
        )
    if isinstance(args, RescheduleAppointment):
        current = await _appointment_window(ctx, args.appointment_id, zone)
        window = await _slot_window(ctx, args.slot_id, zone)
        return Description(
            f"Move your technician visit from {current} to {window}",
            None,
            None,
            f"Move the technician visit of {name} from {current} to {window}",
            name,
        )
    if isinstance(args, CancelAppointment):
        current = await _appointment_window(ctx, args.appointment_id, zone)
        return Description(
            f"Cancel your technician visit on {current}",
            None,
            None,
            f"Cancel the technician visit of {name} on {current}",
            name,
        )
    raise ValueError(f"{type(args).__name__} is not an action")


async def _slot_window(ctx: AgentContext, slot_id: uuid.UUID, zone: ZoneInfo) -> str:
    slots = await ctx.backoffice.appointment_slots(ctx.account_id, 14)
    slot = next((s for s in slots if s.id == slot_id), None)
    if slot is None:
        raise NotProposableError(
            "invalid_arguments",
            "That slot is not free any more. Call find_appointment_slots and offer the"
            " customer the current times.",
        )
    return timefmt.window(slot.starts_at, slot.ends_at, zone)


async def _appointment_window(ctx: AgentContext, appointment_id: uuid.UUID, zone: ZoneInfo) -> str:
    appointments = await ctx.backoffice.appointments(ctx.account_id)
    found = next((a for a in appointments if a.id == appointment_id), None)
    if found is None or found.status != "booked":
        raise NotProposableError(
            "invalid_arguments", "No such booked visit; see list_appointments."
        )
    return timefmt.window(found.starts_at, found.ends_at, zone)


# --- The action graph -------------------------------------------------------------------


class ActionState(TypedDict):
    request_id: str
    action: str
    arguments: dict[str, Any]
    # The last resume value: {"decision": "confirmed", "needs_approval": bool},
    # {"decision": "approved"}, or a decision that ends the request.
    decision: NotRequired[dict[str, Any]]
    # The backoffice outcome: {"status", "data", "replayed"}.
    result: NotRequired[dict[str, Any]]


class ActionUnavailableError(Exception):
    """The backoffice did not answer: whether the write happened is unknown. The graph
    stays at `execute`, and the next `advance` sends the same key again."""


def build_action_graph(
    checkpointer: BaseCheckpointSaver[Any] | None,
) -> CompiledStateGraph[ActionState, AgentContext, ActionState, ActionState]:
    def await_confirmation(state: ActionState) -> dict[str, Any]:
        # Only the interrupt: this node re-runs from here when resumed.
        return {"decision": interrupt({"waiting_for": "customer"})}

    def after_confirmation(state: ActionState) -> Literal["await_approval", "execute", "__end__"]:
        decision = state.get("decision") or {}
        if decision.get("decision") != "confirmed":
            return "__end__"
        return "await_approval" if decision.get("needs_approval") else "execute"

    def await_approval(state: ActionState) -> dict[str, Any]:
        return {"decision": interrupt({"waiting_for": "operator"})}

    def after_approval(state: ActionState) -> Literal["execute", "__end__"]:
        decision = state.get("decision") or {}
        return "execute" if decision.get("decision") == "approved" else "__end__"

    async def execute(state: ActionState, runtime: Runtime[AgentContext]) -> dict[str, Any]:
        ctx = runtime.context
        parsed = parse_arguments(state["action"], state["arguments"])
        if isinstance(parsed, ToolResult):
            # Validated when proposed; only a changed schema can get here.
            return {"result": {"status": parsed.status, "data": parsed.data, "replayed": False}}
        if ctx.before_write is not None:
            await ctx.before_write()
        result = await execute_tool(
            state["action"], parsed, ctx, action_key(uuid.UUID(state["request_id"]))
        )
        if result.status == "unavailable":
            raise ActionUnavailableError
        return {
            "result": {"status": result.status, "data": result.data, "replayed": result.replayed}
        }

    builder = StateGraph(ActionState, context_schema=AgentContext)
    builder.add_node("await_confirmation", await_confirmation)
    builder.add_node("await_approval", await_approval)
    builder.add_node("execute", execute)
    builder.add_edge(START, "await_confirmation")
    builder.add_conditional_edges(
        "await_confirmation", after_confirmation, ["await_approval", "execute", END]
    )
    builder.add_conditional_edges("await_approval", after_approval, ["execute", END])
    builder.add_edge("execute", END)
    return builder.compile(checkpointer=checkpointer)


Stage = Literal["waiting_for_customer", "waiting_for_operator", "executed", "failed", "ended"]


@dataclass(frozen=True)
class Progress:
    stage: Stage
    # For executed and failed: the backoffice's answer.
    result: dict[str, Any] | None = None


# The API's statuses, by what they mean for the graph.
_CONFIRMED = {"confirmed": False, "pending_approval": True, "approved": True}
_ENDED = {"cancelled", "expired", "rejected"}


class ActionRunner:
    """Moves action graphs forward to match their requests' recorded status."""

    def __init__(self, checkpointer: BaseCheckpointSaver[Any] | None) -> None:
        self.graph = build_action_graph(checkpointer)

    @staticmethod
    def _config(request_id: uuid.UUID) -> RunnableConfig:
        return {"configurable": {"thread_id": thread_id(request_id)}}

    async def start(
        self, ctx: AgentContext, request_id: uuid.UUID, action: str, arguments: dict[str, Any]
    ) -> None:
        """Runs a new request's graph up to its first interrupt. Safe to repeat."""
        snapshot = await self.graph.aget_state(self._config(request_id))
        if snapshot.values:
            return
        initial: ActionState = {
            "request_id": str(request_id),
            "action": action,
            "arguments": arguments,
        }
        await self.graph.ainvoke(initial, self._config(request_id), context=ctx, durability="sync")

    async def advance(
        self,
        ctx: AgentContext,
        request_id: uuid.UUID,
        action: str,
        arguments: dict[str, Any],
        status: str,
    ) -> Progress:
        """Resumes the graph with the decision `status` records, finishes an execution
        that was interrupted, or reports where the request stands. Raises
        ActionUnavailableError when the backoffice did not answer the write."""
        config = self._config(request_id)
        await self.start(ctx, request_id, action, arguments)
        # At most: resume confirmation, resume approval, finish execute.
        for _ in range(4):
            snapshot = await self.graph.aget_state(config)
            if not snapshot.next:
                return _finished(snapshot.values)
            waiting = next((t.name for t in snapshot.tasks if t.interrupts), None)
            if waiting is None:
                # Stopped mid-step (a crash, or an unavailable backoffice): re-run it.
                await self.graph.ainvoke(None, config, context=ctx, durability="sync")
                continue
            resume = _resume_value(waiting, status)
            if resume is None:
                return Progress(
                    "waiting_for_customer"
                    if waiting == "await_confirmation"
                    else "waiting_for_operator"
                )
            await self.graph.ainvoke(Command(resume=resume), config, context=ctx, durability="sync")
        raise RuntimeError(f"action graph {request_id} did not settle")


def _resume_value(waiting: str, status: str) -> dict[str, Any] | None:
    if status in _ENDED:
        return {"decision": status}
    if waiting == "await_confirmation" and status in _CONFIRMED:
        return {"decision": "confirmed", "needs_approval": _CONFIRMED[status]}
    if waiting == "await_approval" and status == "approved":
        return {"decision": "approved"}
    return None


def _finished(values: dict[str, Any]) -> Progress:
    result = values.get("result")
    if result is None:
        return Progress("ended")
    return Progress("executed" if result["status"] == "ok" else "failed", result)
