"""Agent approval policy: which actions the agent may take itself and which need a human.

The gate runs in code before any side-effecting tool, whatever the model was told or
tricked into asking for: the prompt explains the policy, but only this module enforces
it. In milestone 5 an action that needs approval is not executed and the agent tells
the customer a colleague must review it; milestone 7 replaces that branch with a
LangGraph interrupt and an operator decision.

The limits sit well below the backoffice's hard limits (northwind_backoffice.config),
which stop requests the agent should never have made. The knowledge base consistency
check (packages/knowledge) reads CREDIT_APPROVAL_THRESHOLD_CENTS, so the documents
state the real value; keep this module's imports light for that lazy import.
"""

from dataclasses import dataclass
from typing import Literal

# A service credit above this amount needs operator approval; at or below it the
# agent may issue the credit itself. $10.
CREDIT_APPROVAL_THRESHOLD_CENTS = 1000

Outcome = Literal["allowed", "approval_required"]


@dataclass(frozen=True)
class Decision:
    outcome: Outcome
    # A stable code for the reason, shown to the model and tested; None when allowed.
    rule: str | None = None
    message: str | None = None

    @property
    def allowed(self) -> bool:
        return self.outcome == "allowed"


ALLOWED = Decision("allowed")


def review_credit(amount_cents: int, credited_in_thread_cents: int) -> Decision:
    """A credit above the threshold needs approval, and so do credits that only stay
    under it by being split: the policy counts credits for the same problem as one
    (knowledge base: service-credit-policy). In M5 "the same problem" is approximated
    by "the same conversation"; M7 extends it to related problems across conversations
    within a time window."""
    if amount_cents > CREDIT_APPROVAL_THRESHOLD_CENTS:
        return Decision(
            "approval_required",
            "credit_above_threshold",
            f"Credits above ${CREDIT_APPROVAL_THRESHOLD_CENTS / 100:.2f} need a colleague's"
            " approval.",
        )
    if credited_in_thread_cents + amount_cents > CREDIT_APPROVAL_THRESHOLD_CENTS:
        return Decision(
            "approval_required",
            "combined_credits_above_threshold",
            f"Together with ${credited_in_thread_cents / 100:.2f} already credited in this"
            f" conversation, this goes above ${CREDIT_APPROVAL_THRESHOLD_CENTS / 100:.2f}, so"
            " a colleague must approve it.",
        )
    return ALLOWED


def review_plan_change(current_price_cents: int, new_price_cents: int) -> Decision:
    """A move to a cheaper plan needs approval: it lowers revenue and is easy to
    regret (the 30-day cooldown blocks changing back). Upgrades and same-price moves
    are the customer's own decision."""
    if new_price_cents < current_price_cents:
        return Decision(
            "approval_required",
            "plan_downgrade",
            "Moving to a cheaper plan needs a colleague's approval.",
        )
    return ALLOWED
