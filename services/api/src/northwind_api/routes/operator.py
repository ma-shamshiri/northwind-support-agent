"""Operator-only routes: the approval queue, a request's full record, and decisions.

These are the first routes only operators may use: a customer token gets 403. An
operator decides only requests waiting for approval (`pending_approval`); everything
else (confirming for a customer, deciding twice, deciding an expired request) is
refused, so the only way an action runs without the customer is not there at all.

The decision is one conditional UPDATE (actions.transition): of two operators
deciding at once, exactly one wins and the other gets 409. An approval runs the
action in a background turn of the customer's thread (runner.py); a rejection is
reported to the customer in plain words, with the operator's note.
"""

import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api import actions
from northwind_api.actions import ActionConflictError
from northwind_api.auth import require_role
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.models import (
    ActionRequest,
    ActionStatus,
    ActorType,
    AuditEventType,
    Message,
    Role,
    User,
)
from northwind_api.schemas import (
    AuditEventOut,
    DecisionIn,
    EvidenceOut,
    MessageOut,
    OperatorRequestDetailOut,
    OperatorRequestListOut,
    OperatorRequestOut,
    TraceEntryOut,
)
from northwind_api.sessions import Principal
from northwind_api.state import AppState, get_state

router = APIRouter(prefix="/v1/operator", tags=["operator"])

Operator = Annotated[Principal, Depends(require_role(Role.OPERATOR))]
State = Annotated[AppState, Depends(get_state)]

_ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (401, 403, 404)
}
# Long tool results (knowledge sections) are cut for the trace view.
TRACE_TEXT_CHARS = 1500
_STATUS = re.compile(r'<tool_result name="[^"]*" status="([^"]+)">')


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "Action request not found.")


async def _expire(db: AsyncSession, state: AppState, request_id: uuid.UUID | None = None) -> None:
    for expired in await actions.expire_overdue(db, request_id=request_id):
        await db.commit()
        await state.turn_events.publish_thread(
            expired.thread_id,
            "messages.changed",
            action_request_id=str(expired.id),
            status="expired",
        )
    await db.commit()


async def _summary(db: AsyncSession, request: ActionRequest) -> OperatorRequestOut:
    age, left = (
        await db.execute(
            select(
                func.extract("epoch", func.now() - request.created_at),
                func.extract("epoch", request.expires_at - func.now()),
            )
        )
    ).one()
    policy = request.policy or {}
    return OperatorRequestOut(
        id=request.id,
        thread_id=request.thread_id,
        action=request.action,
        summary=request.summary,
        operator_summary=request.operator_summary or request.summary,
        customer_name=request.customer_name,
        status=request.status,
        credit_cents=request.credit_cents,
        rule=policy.get("rule") or request.approval_rule,
        created_at=request.created_at,
        updated_at=request.updated_at,
        expires_at=request.expires_at,
        age_seconds=max(0, int(age)),
        expires_in_seconds=max(0, int(left)),
    )


@router.get("/action-requests", responses=_ERRORS)
async def list_requests(
    principal: Operator,
    db: DbSession,
    state: State,
    status: ActionStatus = ActionStatus.PENDING_APPROVAL,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> OperatorRequestListOut:
    """The approval queue by default: requests waiting for an operator, newest first."""
    await _expire(db, state)
    rows = await db.scalars(
        select(ActionRequest)
        .where(ActionRequest.status == status)
        .order_by(ActionRequest.created_at.desc(), ActionRequest.id)
        .limit(limit)
    )
    return OperatorRequestListOut(items=[await _summary(db, r) for r in rows])


def _trace(messages: list[BaseMessage]) -> list[TraceEntryOut]:
    """The agent's view of the conversation: customer messages, tool calls with their
    exact arguments, tool results with their status, and the replies."""
    entries: list[TraceEntryOut] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            entries.append(TraceEntryOut(kind="customer", text=message.text))
        elif isinstance(message, AIMessage):
            for tool_call in message.tool_calls:
                if tool_call["name"] == "respond":
                    entries.append(
                        TraceEntryOut(
                            kind="reply",
                            name=str(tool_call["args"].get("kind")),
                            text=str(tool_call["args"].get("reply", "")),
                        )
                    )
                else:
                    entries.append(
                        TraceEntryOut(
                            kind="tool_call", name=tool_call["name"], arguments=tool_call["args"]
                        )
                    )
            if not message.tool_calls and message.text:
                entries.append(TraceEntryOut(kind="assistant", text=message.text))
        elif isinstance(message, ToolMessage):
            if message.name == "respond" or message.text == "Delivered to the customer.":
                continue
            header, _, body = message.text.partition("\n")
            found = _STATUS.match(header)
            status = found.group(1) if found else None
            body = body.removesuffix("</tool_result>").strip() or message.text
            if len(body) > TRACE_TEXT_CHARS:
                body = body[:TRACE_TEXT_CHARS].rstrip() + " [...]"
            entries.append(
                TraceEntryOut(kind="tool_result", name=message.name, status=status, text=body)
            )
    return entries


async def _emails(db: AsyncSession, ids: set[uuid.UUID]) -> dict[uuid.UUID, str]:
    if not ids:
        return {}
    rows = await db.execute(select(User.id, User.email).where(User.id.in_(ids)))
    return {user_id: email for user_id, email in rows if email}


@router.get("/action-requests/{request_id}", responses=_ERRORS)
async def get_request(
    request_id: uuid.UUID, principal: Operator, db: DbSession, state: State
) -> OperatorRequestDetailOut:
    await _expire(db, state, request_id)
    request = await actions.get(db, request_id)
    if request is None:
        raise _not_found()
    messages = list(
        await db.scalars(
            select(Message)
            .where(Message.thread_id == request.thread_id)
            .order_by(Message.created_at, Message.id)
        )
    )
    trace: list[TraceEntryOut] = []
    if state.agent is not None:
        snapshot = await state.agent.graph.aget_state(
            {"configurable": {"thread_id": str(request.thread_id)}}
        )
        trace = _trace(snapshot.values.get("messages", []))
    audit = await actions.audit_log(db, request.id)
    emails = await _emails(
        db,
        {e.actor_user_id for e in audit if e.actor_type == ActorType.OPERATOR and e.actor_user_id}
        | ({request.decided_by} if request.decided_by else set()),
    )
    summary = await _summary(db, request)
    if request.status == ActionStatus.APPROVED and state.runner is not None:
        # Approved but not run (the thread was busy, or a process stopped first).
        await state.runner.kick(request.thread_id)
    return OperatorRequestDetailOut(
        **summary.model_dump(),
        arguments=request.arguments,
        agent_note=request.arguments.get("note") or None,
        evidence=[EvidenceOut.model_validate(e) for e in request.evidence or []],
        policy=request.policy,
        decision_note=request.decision_note,
        decided_by=emails.get(request.decided_by) if request.decided_by else None,
        result=request.result,
        messages=[MessageOut.model_validate(m) for m in messages],
        trace=trace,
        audit=[
            AuditEventOut(
                id=e.id,
                event=e.event.value,
                actor_type=e.actor_type.value,
                actor=emails.get(e.actor_user_id) if e.actor_user_id else None,
                details=e.details,
                created_at=e.created_at,
            )
            for e in audit
        ],
    )


@router.post(
    "/action-requests/{request_id}/decision",
    responses={**_ERRORS, 409: {"model": ErrorResponse}},
)
async def decide(
    request_id: uuid.UUID,
    body: DecisionIn,
    principal: Operator,
    db: DbSession,
    state: State,
) -> OperatorRequestOut:
    """Approve or reject a request waiting for approval. 409 if it is not waiting
    (already decided, expired, or never needed an operator)."""
    await _expire(db, state, request_id)
    if await actions.get(db, request_id) is None:
        raise _not_found()
    approve = body.decision == "approve"
    note = body.note.strip() if body.note else None
    try:
        decided = await actions.transition(
            db,
            request_id,
            expected=(ActionStatus.PENDING_APPROVAL,),
            to=ActionStatus.APPROVED if approve else ActionStatus.REJECTED,
            event=AuditEventType.APPROVED if approve else AuditEventType.REJECTED,
            actor=ActorType.OPERATOR,
            actor_user_id=principal.user_id,
            details={"note": note} if note else None,
            decided_by=principal.user_id,
            decision_note=note,
        )
    except ActionConflictError:
        await db.rollback()
        raise ApiError(
            409,
            "action_request_conflict",
            "This request is not waiting for approval: it was decided, or it expired.",
        ) from None
    await db.commit()
    if approve:
        if state.runner is not None:
            # Runs now, or when the customer's running turn ends (runner.kick).
            await state.runner.start_action(decided.thread_id, decided.id)
    elif state.actions is not None:
        await state.actions.report(decided)
        await state.turn_events.publish_thread(
            decided.thread_id,
            "messages.changed",
            action_request_id=str(decided.id),
            status=decided.status.value,
        )
    return await _summary(db, decided)
