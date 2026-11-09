"""The policy gate and idempotency keys for side-effecting tool calls.

Both run in code before a write executes, whatever the model was told or tricked into
asking for. The graph (checkpoint 4) calls `review` for every parsed tool call in a
node of its own, before the tool node; milestone 7 turns its `approval_required`
branch into a LangGraph interrupt.

Idempotency keys come from the LangGraph thread ID and the model's tool-call ID, both
stored in the checkpoint before the tool runs. If the process dies after the backoffice
commits a write but before the result is checkpointed, the resumed tool node sends the
same key and the backoffice replays its stored response: one side effect, never two.
A key is never generated randomly at execution time.

A model that repeats the same write with the same arguments in one turn (typically
after an "unavailable" result) gets the first call's key, so a retry after a timeout
replays instead of, say, issuing a second credit.
"""

import json
import uuid
from collections.abc import Mapping

from agent_core.backoffice import BackofficeError
from agent_core.context import AgentContext
from agent_core.policy import Decision, review_credit, review_plan_change
from agent_core.tools import ChangePlan, IssueCredit, ToolArgs, ToolResult

# Fixed namespace for uuid5: the same thread and tool call always give the same key.
_KEY_NAMESPACE = uuid.UUID("6f1d3c52-8a0e-4c6b-9f1e-2b7d4a9c0e11")


def idempotency_key(thread_id: uuid.UUID, tool_call_id: str) -> str:
    return str(uuid.uuid5(_KEY_NAMESPACE, f"{thread_id}:{tool_call_id}"))


def write_fingerprint(name: str, args: ToolArgs) -> str:
    """Identifies "the same write with the same arguments" within a turn."""
    return json.dumps({"tool": name, "args": args.model_dump(mode="json")}, sort_keys=True)


def key_for(
    thread_id: uuid.UUID, tool_call_id: str, fingerprint: str, earlier: Mapping[str, str]
) -> str:
    """The key of an identical earlier write in this turn, else this call's own key."""
    return earlier.get(fingerprint) or idempotency_key(thread_id, tool_call_id)


async def review(
    name: str, args: ToolArgs, ctx: AgentContext, credited_in_thread_cents: int
) -> ToolResult | None:
    """None if the call may run; otherwise the result to give the model instead.

    Fails closed: if the facts needed for a decision cannot be read, the call does not
    run and the model is told the system is unavailable.
    """
    if isinstance(args, IssueCredit):
        decision = review_credit(args.amount_cents, credited_in_thread_cents)
    elif isinstance(args, ChangePlan):
        try:
            account = await ctx.backoffice.account(ctx.account_id)
            plans = {plan.id: plan for plan in await ctx.backoffice.plans()}
        except BackofficeError:
            return ToolResult(
                name,
                "unavailable",
                {"message": "The system is temporarily unavailable; the plan was not changed."},
            )
        target = plans.get(args.to_plan_id)
        if target is None:
            # Unknown plan: let the backoffice reject it with its own plan_not_found.
            return None
        decision = review_plan_change(account.plan.monthly_price_cents, target.monthly_price_cents)
    else:
        return None
    return None if decision.allowed else _approval_required(name, decision)


def _approval_required(name: str, decision: Decision) -> ToolResult:
    return ToolResult(
        name,
        "approval_required",
        {
            "rule": decision.rule,
            "message": decision.message,
            "next_step": (
                "This was not done. Tell the customer that a colleague needs to review it"
                " and that they will hear back; do not try again or split it up."
            ),
        },
    )
