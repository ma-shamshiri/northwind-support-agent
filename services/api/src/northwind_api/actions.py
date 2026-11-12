"""Action requests: the state machine, its audit log, and lazy expiry.

An action request is a write the agent wants to make (book, reschedule, cancel,
credit, plan change). It runs only after the customer confirms it, and, when policy
requires, after an operator approves it:

    proposed --confirm--> confirmed ----------------------> executed | failed
       |          \\-----> pending_approval --approve--> approved --> executed | failed
       |                        |--reject--> rejected
       |                        \\--expire--> expired
       |--decline / superseded--> cancelled
       \\--expire--> expired

Every transition is one conditional UPDATE (`WHERE id = :id AND status = :expected`).
Of two decisions racing for the same request, Postgres lets exactly one change the
row; the other matches nothing and gets ActionConflictError. Each transition writes
its audit row in the same transaction, so the log never misses or invents a change.

Expiry is lazy until the worker exists (milestone D): reads and decisions first
expire what is overdue, and `northwind-api expire-action-requests` does it in bulk.
The customer is told in the thread, in the same transaction as the expiry.

Functions here do not commit: callers combine a transition with their other writes
(a message, a turn) and commit once.
"""

import uuid
from collections.abc import Collection, Sequence
from datetime import timedelta
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api import outbox
from northwind_api.models import (
    ActionRequest,
    ActionStatus,
    ActorType,
    AuditEvent,
    AuditEventType,
    Message,
    MessageRole,
)

S = ActionStatus
TRANSITIONS: dict[ActionStatus, frozenset[ActionStatus]] = {
    S.PROPOSED: frozenset({S.CONFIRMED, S.PENDING_APPROVAL, S.CANCELLED, S.EXPIRED}),
    S.PENDING_APPROVAL: frozenset({S.APPROVED, S.REJECTED, S.EXPIRED}),
    S.CONFIRMED: frozenset({S.EXECUTED, S.FAILED}),
    S.APPROVED: frozenset({S.EXECUTED, S.FAILED}),
}
WAITING = (S.PROPOSED, S.PENDING_APPROVAL)
# Authorized and not yet run: what `advance` executes (turns, the action graph).
READY = (S.CONFIRMED, S.APPROVED)


class ActionConflictError(Exception):
    """The request was not in the expected status: another decision won, it expired,
    or it was never in that state."""


def _expires(seconds: int) -> object:
    return func.now() + timedelta(seconds=seconds)


async def audit(
    db: AsyncSession,
    request_id: uuid.UUID,
    event: AuditEventType,
    actor: ActorType,
    actor_user_id: uuid.UUID | None,
    details: dict[str, Any] | None,
) -> None:
    db.add(
        AuditEvent(
            action_request_id=request_id,
            actor_type=actor,
            actor_user_id=actor_user_id,
            event=event,
            details=details or {},
        )
    )
    await db.flush()


async def create(
    db: AsyncSession,
    *,
    thread_id: uuid.UUID,
    account_id: uuid.UUID,
    action: str,
    arguments: dict[str, Any],
    summary: str,
    credit_cents: int | None,
    proposed_turn_id: uuid.UUID,
    ttl_seconds: int,
    tool_call_id: str,
    approval_rule: str | None = None,
    details: dict[str, Any] | None = None,
    operator_summary: str | None = None,
    customer_name: str | None = None,
    evidence: list[dict[str, str]] | None = None,
) -> ActionRequest:
    """A new proposal. An earlier proposal of the thread still waiting for the customer
    is cancelled first (superseded), so a "yes" can only ever mean the latest one."""
    earlier = await db.scalar(
        select(ActionRequest.id).where(
            ActionRequest.thread_id == thread_id, ActionRequest.status == S.PROPOSED
        )
    )
    if earlier is not None:
        await transition(
            db,
            earlier,
            expected=(S.PROPOSED,),
            to=S.CANCELLED,
            event=AuditEventType.SUPERSEDED,
            actor=ActorType.AGENT,
        )
    request = ActionRequest(
        id=uuid.uuid4(),
        thread_id=thread_id,
        account_id=account_id,
        action=action,
        arguments=arguments,
        summary=summary,
        operator_summary=operator_summary,
        customer_name=customer_name,
        evidence=evidence,
        credit_cents=credit_cents,
        tool_call_id=tool_call_id,
        approval_rule=approval_rule,
        status=S.PROPOSED,
        proposed_turn_id=proposed_turn_id,
        expires_at=_expires(ttl_seconds),
    )
    db.add(request)
    await db.flush()
    await audit(db, request.id, AuditEventType.PROPOSED, ActorType.AGENT, None, details)
    await db.refresh(request)
    return request


async def transition(
    db: AsyncSession,
    request_id: uuid.UUID,
    *,
    expected: Collection[ActionStatus],
    to: ActionStatus,
    event: AuditEventType,
    actor: ActorType,
    actor_user_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    **values: Any,
) -> ActionRequest:
    """Moves the request from one of `expected` to `to`, with its audit row. Raises
    ActionConflictError if the row is in none of `expected` by the time the UPDATE
    runs. `values` are further columns to set (policy, result, expires_at, ...)."""
    for source in expected:
        if to not in TRANSITIONS.get(source, frozenset()):
            # A programming error, not a race: this transition does not exist.
            raise ValueError(f"no transition from {source} to {to}")
    changed: ActionRequest | None = await db.scalar(
        update(ActionRequest)
        .where(ActionRequest.id == request_id, ActionRequest.status.in_(list(expected)))
        .values(status=to, updated_at=func.now(), **values)
        .returning(ActionRequest)
        .execution_options(populate_existing=True)
    )
    if changed is None:
        raise ActionConflictError
    await audit(db, request_id, event, actor, actor_user_id, details)
    if to in outbox.NOTIFIED:
        _notify(db, changed)
    return changed


def _notify(db: AsyncSession, request: ActionRequest) -> None:
    outbox.add(
        db,
        outbox.CUSTOMER_NOTIFICATION,
        {
            "action_request_id": str(request.id),
            "thread_id": str(request.thread_id),
            "status": request.status.value,
        },
    )


def expiry_message(request: ActionRequest) -> str:
    # The policy decision is recorded at confirmation, so a request without one was
    # still waiting for the customer.
    if request.policy is None:
        return (
            "This request expired before it was confirmed, so nothing was changed:"
            f" {request.summary}. Ask me again if you still want it."
        )
    return (
        "A colleague could not review this request in time, so it expired and nothing"
        f" was changed: {request.summary}. Ask me again if you still want it."
    )


async def expire_overdue(
    db: AsyncSession,
    *,
    thread_id: uuid.UUID | None = None,
    request_id: uuid.UUID | None = None,
) -> Sequence[ActionRequest]:
    """Expires waiting requests whose deadline has passed (all of them, one thread's,
    or one request), and tells each customer in the thread."""
    conditions = [ActionRequest.status.in_(WAITING), ActionRequest.expires_at < func.now()]
    if thread_id is not None:
        conditions.append(ActionRequest.thread_id == thread_id)
    if request_id is not None:
        conditions.append(ActionRequest.id == request_id)
    expired = list(
        await db.scalars(
            update(ActionRequest)
            .where(*conditions)
            .values(status=S.EXPIRED, updated_at=func.now())
            .returning(ActionRequest)
            .execution_options(populate_existing=True)
        )
    )
    for request in expired:
        await audit(db, request.id, AuditEventType.EXPIRED, ActorType.SYSTEM, None, None)
        _notify(db, request)
        db.add(
            Message(
                thread_id=request.thread_id,
                role=MessageRole.ASSISTANT,
                content=expiry_message(request),
                kind="action_result",
                action_request_id=request.id,
                created_at=func.clock_timestamp(),
            )
        )
    await db.flush()
    return expired


async def get(db: AsyncSession, request_id: uuid.UUID) -> ActionRequest | None:
    result: ActionRequest | None = await db.scalar(
        select(ActionRequest)
        .where(ActionRequest.id == request_id)
        .execution_options(populate_existing=True)
    )
    return result


async def audit_log(db: AsyncSession, request_id: uuid.UUID) -> list[AuditEvent]:
    return list(
        await db.scalars(
            select(AuditEvent)
            .where(AuditEvent.action_request_id == request_id)
            .order_by(AuditEvent.id)
        )
    )
