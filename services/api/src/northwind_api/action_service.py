"""Proposing, confirming and running action requests (milestone B, ADR 0006).

The conversation graph reaches this module through `TurnActions`, the API's
implementation of agent_core's ActionRequests port, bound to one running turn. The
confirm and decline routes and operator decisions (later checkpoints) use
ActionService directly. In every path:

- The account is the thread owner's, from the users row, never from the model, the
  request body or the operator.
- A confirmation must come from a later customer turn than the proposal: the turn
  that proposed a request can never confirm it, so nothing read in that turn (a
  document, a tool result, an injected instruction) can confirm on the customer's
  behalf. The button route needs the proposing turn to have finished.
- The split-credit rule is applied at confirmation, under an advisory lock on the
  account, so two conversations confirming at once cannot both stay under the
  threshold: credits issued in the last 7 days (the backoffice's credit history, the
  source of truth) plus this account's confirmed and pending requests count together.
  If the history cannot be read, the request goes to an operator (fails closed).
- `advance` moves the request's action graph to match its status and records what
  the backoffice answered; any process may call it again after a crash.

Messages to the customer about a request are templates filled from the stored
request and the backoffice's answer (`outcome_text`), never model output, so they
describe only what actually happened.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core import spoken, voice_consent
from agent_core.actions import ActionRunner, ActionUnavailableError
from agent_core.backoffice import BackofficeError
from agent_core.context import ActionView, AgentContext
from agent_core.policy import CREDIT_COMBINE_WINDOW_DAYS, review_credit
from northwind_api import actions
from northwind_api.actions import READY, ActionConflictError
from northwind_api.models import (
    ActionRequest,
    ActionStatus,
    ActorType,
    AgentTurn,
    AuditEventType,
    Message,
    MessageRole,
    Thread,
    TurnStatus,
)

logger = logging.getLogger(__name__)

S = ActionStatus
# The rule recorded when the credit history could not be read: an operator decides.
POLICY_UNAVAILABLE = "policy_check_unavailable"
# Customers are told when to expect an operator's decision; the knowledge base
# (service-credit-policy) promises a review, not a time, so this stays vague.
REVIEW_TIME = "A colleague usually reviews these within a few hours"

Refusal = Literal[
    "not_found",
    "same_turn",
    "proposal_not_finished",
    "not_waiting",
    "not_clear_yes",
    "read_back_not_heard",
]

_REFUSALS: dict[Refusal, str] = {
    "not_found": "There is no such request in this conversation.",
    "same_turn": (
        "Not confirmed: a request can only be confirmed in a later message than the one"
        " it was proposed in."
    ),
    "proposal_not_finished": "Not confirmed yet: the proposal is still being written.",
    "not_waiting": "This request is no longer waiting for a confirmation.",
    "not_clear_yes": (
        "Not confirmed: on a call only a clear yes confirms. Ask the customer to say yes"
        " to confirm, or no to cancel."
    ),
    "read_back_not_heard": (
        "Not confirmed yet: the customer talked over the summary of this request. Reply"
        ' with only a short acknowledgement, such as "Of course.": the summary is read'
        " to them again after your reply, with the question. Do not explain why, and do"
        " not propose the request again."
    ),
}


def outcome_text(request: ActionRequest) -> str:
    """What happened to the request, for the customer and the model. A template: it
    says only what the stored request records."""
    summary = request.summary
    status = request.status
    if status == S.PROPOSED:
        return f"Waiting for your confirmation: {summary}."
    if status == S.PENDING_APPROVAL:
        return (
            f"Confirmed, and waiting for a colleague's approval: {summary}. {REVIEW_TIME};"
            " the outcome will appear in this conversation."
        )
    if status in READY:
        # Authorized, but the backoffice has not answered yet (or is being called).
        return (
            f"Confirmed, but not completed yet: {summary}. The billing system did not"
            " answer; I will try again, and nothing will happen twice."
        )
    if status == S.EXECUTED:
        return _done_text(request)
    if status == S.FAILED:
        reason = (request.result or {}).get("data", {}).get("message") or "it was refused"
        return f"This could not be done, so nothing was changed: {summary}. Reason: {reason}"
    if status == S.REJECTED:
        note = f" Their note: {request.decision_note}" if request.decision_note else ""
        return (
            "A colleague reviewed this request and did not approve it, so nothing was"
            f" changed: {summary}.{note}"
        )
    if status == S.CANCELLED:
        return f"Withdrawn; nothing was changed: {summary}."
    return actions.expiry_message(request)


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def _done_text(request: ActionRequest) -> str:
    """The customer's message once an action ran: a friendlier template, still filled
    only from the stored request and the backoffice's answer (`result.data`)."""
    data = (request.result or {}).get("data") or {}
    window = data.get("window") if isinstance(data, dict) else None
    if request.action == "issue_credit":
        # The summary already says it appears on the next invoice (credits-on-invoice).
        return f"All set: {_lower_first(request.summary)}. It has been added to your account."

    if request.action == "book_appointment" and window:
        return (
            f"All set: your technician visit is booked for {window}, your local time. If"
            " you need to move or cancel it, just tell me here."
        )
    if request.action == "reschedule_appointment" and window:
        return f"All set: your technician visit is now on {window}, your local time."
    if request.action == "cancel_appointment" and window:
        return f"All set: your technician visit on {window} is cancelled."
    if request.action == "change_plan" and isinstance(data, dict) and data.get("effective_on"):
        change = request.summary.removeprefix("Change your plan ")
        return f"All set: your plan has been changed {change}, effective {data['effective_on']}."
    return f"All set: {request.summary}."


def to_view(request: ActionRequest, message: str | None = None) -> ActionView:
    return ActionView(
        request_id=request.id,
        action=request.action,
        summary=request.summary,
        status=request.status.value,
        message=message or outcome_text(request),
        expires=None,
    )


async def _spoken_refusal(
    db: AsyncSession, request: ActionRequest, confirming_turn_id: uuid.UUID
) -> Refusal | None:
    """The stricter rules for a confirmation said on a call (ADR 0009, decision 44):
    a clear yes, after a read-back the customer heard to the end. Typed confirmations
    keep the text rules only (author's decision)."""
    said = await db.scalar(
        select(Message)
        .join(AgentTurn, AgentTurn.user_message_id == Message.id)
        .where(AgentTurn.id == confirming_turn_id)
    )
    if said is None or said.channel != "voice":
        return None
    if not voice_consent.is_clear_yes(said.content):
        return "not_clear_yes"
    # The latest read-back of this request: after one that was not heard, code reads
    # the request again (graph `_with_read_back`), and the yes answers that one. The
    # first one only, as before 2026-11-26, made a request whose read-back was talked
    # over impossible to confirm (cluster call).
    read_back = await db.scalar(
        select(Message)
        .where(
            Message.action_request_id == request.id,
            Message.role == MessageRole.ASSISTANT,
            Message.kind == "confirmation_request",
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )
    # No stored read-back yet means the proposing turn has not finished, so nothing
    # was said: refused. A proposal shown in text was read on screen.
    if read_back is None or (
        read_back.channel == "voice"
        and not spoken.read_back_heard(
            read_back.content, read_back.spoken_content, interrupted=read_back.interrupted
        )
    ):
        return "read_back_not_heard"
    return None


@dataclass(frozen=True)
class Confirmation:
    request: ActionRequest | None
    refused: Refusal | None = None
    # True when this call changed the request (not a repeat or a refusal).
    changed: bool = False


def report_message(request: ActionRequest) -> Message:
    """The customer-facing report on a request, from the stored request alone."""
    kind = "approval_pending" if request.status == S.PENDING_APPROVAL else "action_result"
    return Message(
        thread_id=request.thread_id,
        role=MessageRole.ASSISTANT,
        content=outcome_text(request),
        kind=kind,
        action_request_id=request.id,
        created_at=func.clock_timestamp(),
    )


async def _owner(db: AsyncSession, thread_id: uuid.UUID) -> uuid.UUID:
    """The customer who owns the thread: the only person who can confirm its requests."""
    owner: uuid.UUID = (
        await db.scalars(select(Thread.owner_id).where(Thread.id == thread_id))
    ).one()
    return owner


def _lock_key(account_id: uuid.UUID) -> int:
    # pg_advisory_xact_lock takes a signed 64-bit key; held until the transaction ends.
    return int.from_bytes(account_id.bytes[:8], "big", signed=True)


class ActionService:
    def __init__(
        self,
        *,
        sessions: async_sessionmaker[AsyncSession],
        runner: ActionRunner,
        confirmation_ttl_seconds: int,
        approval_ttl_seconds: int,
    ) -> None:
        self.sessions = sessions
        self.runner = runner
        self.confirmation_ttl = confirmation_ttl_seconds
        self.approval_ttl = approval_ttl_seconds

    def for_turn(
        self,
        *,
        thread_id: uuid.UUID,
        account_id: uuid.UUID,
        turn_id: uuid.UUID,
        context: Callable[[], AgentContext],
    ) -> "TurnActions":
        return TurnActions(self, thread_id, account_id, turn_id, context)

    async def propose(
        self,
        *,
        thread_id: uuid.UUID,
        account_id: uuid.UUID,
        turn_id: uuid.UUID,
        call_id: str,
        action: str,
        arguments: dict[str, Any],
        summary: str,
        credit_cents: int | None,
        approval_rule: str | None,
        ctx: AgentContext,
        operator_summary: str | None = None,
        customer_name: str | None = None,
        evidence: list[dict[str, str]] | None = None,
    ) -> ActionRequest:
        async with self.sessions() as db:
            await actions.expire_overdue(db, thread_id=thread_id)
            existing = await db.scalar(
                select(ActionRequest).where(
                    ActionRequest.thread_id == thread_id, ActionRequest.tool_call_id == call_id
                )
            )
            if existing is None:
                existing = await actions.create(
                    db,
                    thread_id=thread_id,
                    account_id=account_id,
                    action=action,
                    arguments=arguments,
                    summary=summary,
                    credit_cents=credit_cents,
                    proposed_turn_id=turn_id,
                    ttl_seconds=self.confirmation_ttl,
                    tool_call_id=call_id,
                    approval_rule=approval_rule,
                    details={"approval_rule": approval_rule} if approval_rule else None,
                    operator_summary=operator_summary,
                    customer_name=customer_name,
                    evidence=evidence,
                )
            await db.commit()
        # The graph runs to its first interrupt. If this process dies first, the next
        # `advance` starts it: the request row is what matters.
        await self.runner.start(ctx, existing.id, action, arguments)
        return existing

    async def combined_credits(
        self, db: AsyncSession, request: ActionRequest, ctx: AgentContext
    ) -> dict[str, Any]:
        """The account's other credits that count with this one (split-credit rule)."""
        waiting = await db.scalar(
            select(func.coalesce(func.sum(ActionRequest.credit_cents), 0)).where(
                ActionRequest.account_id == request.account_id,
                ActionRequest.status.in_([S.CONFIRMED, S.PENDING_APPROVAL, S.APPROVED]),
                ActionRequest.id != request.id,
            )
        )
        since = datetime.now(UTC) - timedelta(days=CREDIT_COMBINE_WINDOW_DAYS)
        issued = sum(
            credit.amount_cents
            for credit in await ctx.backoffice.credits(request.account_id)
            if credit.created_at >= since
        )
        return {
            "issued_cents": issued,
            "waiting_cents": int(waiting or 0),
            "window_days": CREDIT_COMBINE_WINDOW_DAYS,
        }

    async def _policy(
        self, db: AsyncSession, request: ActionRequest, ctx: AgentContext
    ) -> dict[str, Any]:
        """The binding policy decision, stored on the request."""
        static = request.approval_rule
        if request.credit_cents is None:
            return {"needs_approval": static is not None, "rule": static}
        # Credits: the account's other recent credits are added up even when the
        # amount alone needs approval, so the operator sees them when deciding.
        try:
            combined = await self.combined_credits(db, request, ctx)
        except BackofficeError:
            logger.warning("credit history unavailable; request %s goes to review", request.id)
            return {"needs_approval": True, "rule": static or POLICY_UNAVAILABLE}
        others = combined["issued_cents"] + combined["waiting_cents"]
        decision = review_credit(request.credit_cents, others)
        return {
            "needs_approval": static is not None or not decision.allowed,
            "rule": static or decision.rule,
            "message": decision.message,
            "amount_cents": request.credit_cents,
            **combined,
        }

    async def confirm(
        self,
        request_id: uuid.UUID,
        *,
        thread_id: uuid.UUID,
        confirming_turn_id: uuid.UUID | None,
        ctx: AgentContext,
    ) -> Confirmation:
        """Records the customer's confirmation and decides whether an operator must
        approve. `confirming_turn_id` is the customer turn confirming by message; None
        for the button. Refusals change nothing."""
        async with self.sessions() as db:
            await actions.expire_overdue(db, request_id=request_id)
            request = await db.scalar(
                select(ActionRequest)
                .where(ActionRequest.id == request_id, ActionRequest.thread_id == thread_id)
                .with_for_update()
            )
            if request is None:
                await db.commit()
                return Confirmation(None, "not_found")
            if request.status != S.PROPOSED:
                await db.commit()
                # Already confirmed: a run resumed after a crash (possibly inside a
                # later turn) confirms again, and continues what was authorized. This
                # never authorizes anything new.
                ended = request.status in (S.CANCELLED, S.EXPIRED, S.REJECTED)
                return Confirmation(request, "not_waiting" if ended else None)
            if request.proposed_turn_id == confirming_turn_id:
                await db.commit()
                return Confirmation(request, "same_turn")
            proposing = await db.scalar(
                select(AgentTurn.status).where(AgentTurn.id == request.proposed_turn_id)
            )
            if proposing == TurnStatus.RUNNING:
                await db.commit()
                return Confirmation(request, "proposal_not_finished")
            if confirming_turn_id is not None:
                refusal = await _spoken_refusal(db, request, confirming_turn_id)
                if refusal is not None:
                    await db.commit()
                    return Confirmation(request, refusal)
            await db.execute(
                text("SELECT pg_advisory_xact_lock(:key)"), {"key": _lock_key(request.account_id)}
            )
            policy = await self._policy(db, request, ctx)
            needs = bool(policy["needs_approval"])
            # Waiting for an operator starts its own, longer deadline.
            deadline = (
                {"expires_at": func.now() + timedelta(seconds=self.approval_ttl)} if needs else {}
            )
            confirmed = await actions.transition(
                db,
                request.id,
                expected=(S.PROPOSED,),
                to=S.PENDING_APPROVAL if needs else S.CONFIRMED,
                event=AuditEventType.CONFIRMED,
                actor=ActorType.CUSTOMER,
                actor_user_id=await _owner(db, thread_id),
                details={"by": "message" if confirming_turn_id else "button"},
                policy=policy,
                confirmed_turn_id=confirming_turn_id,
                **deadline,
            )
            if needs:
                await actions.audit(
                    db,
                    request.id,
                    AuditEventType.APPROVAL_REQUESTED,
                    ActorType.SYSTEM,
                    None,
                    {"rule": policy["rule"]},
                )
            await db.commit()
        return Confirmation(confirmed, changed=True)

    async def decline(self, request_id: uuid.UUID, *, thread_id: uuid.UUID) -> Confirmation:
        async with self.sessions() as db:
            await actions.expire_overdue(db, request_id=request_id)
            request = await db.scalar(
                select(ActionRequest).where(
                    ActionRequest.id == request_id, ActionRequest.thread_id == thread_id
                )
            )
            if request is None:
                return Confirmation(None, "not_found")
            try:
                declined = await actions.transition(
                    db,
                    request.id,
                    expected=(S.PROPOSED,),
                    to=S.CANCELLED,
                    event=AuditEventType.DECLINED,
                    actor=ActorType.CUSTOMER,
                    actor_user_id=await _owner(db, thread_id),
                )
            except ActionConflictError:
                # The rollback expires the loaded request; read it again while the
                # session is open, or its status cannot be read afterwards (found by
                # the milestone C evaluation: declining a credit that had already run).
                await db.rollback()
                current = await actions.get(db, request_id)
                return Confirmation(current, "not_waiting")
            await db.commit()
        return Confirmation(declined, changed=True)

    async def report(self, request: ActionRequest) -> Message:
        """Tells the customer in the thread what happened to the request."""
        async with self.sessions() as db:
            message = report_message(request)
            db.add(message)
            await db.commit()
            await db.refresh(message)
        return message

    async def advance(self, request_id: uuid.UUID, ctx: AgentContext) -> ActionRequest:
        """Moves the request's graph to its recorded status and records the outcome of
        an execution. A backoffice that does not answer leaves the request authorized,
        to be advanced again with the same key."""
        async with self.sessions() as db:
            request = await actions.get(db, request_id)
            await db.commit()
        if request is None:
            raise LookupError(request_id)
        try:
            progress = await self.runner.advance(
                ctx, request.id, request.action, request.arguments, request.status.value
            )
        except ActionUnavailableError:
            logger.warning("backoffice did not answer action request %s", request.id)
            return request
        if progress.stage not in ("executed", "failed") or request.status not in READY:
            return request
        executed = progress.stage == "executed"
        async with self.sessions() as db:
            try:
                request = await actions.transition(
                    db,
                    request.id,
                    expected=READY,
                    to=S.EXECUTED if executed else S.FAILED,
                    event=AuditEventType.EXECUTED if executed else AuditEventType.FAILED,
                    actor=ActorType.AGENT,
                    details={"replayed": bool(progress.result and progress.result["replayed"])},
                    result=progress.result,
                )
                await db.commit()
            except ActionConflictError:
                # Another process recorded the same outcome first.
                await db.rollback()
                request = await actions.get(db, request_id) or request
        return request


class TurnActions:
    """agent_core's ActionRequests port for one running customer turn. The turn ID
    comes from the API's turn row, never from the model."""

    def __init__(
        self,
        service: ActionService,
        thread_id: uuid.UUID,
        account_id: uuid.UUID,
        turn_id: uuid.UUID,
        context: Callable[[], AgentContext],
    ) -> None:
        self._service = service
        self._thread_id = thread_id
        self._account_id = account_id
        self._turn_id = turn_id
        self._context = context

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
        request = await self._service.propose(
            thread_id=self._thread_id,
            account_id=self._account_id,
            turn_id=self._turn_id,
            call_id=call_id,
            action=action,
            arguments=arguments,
            summary=summary,
            credit_cents=credit_cents,
            approval_rule=approval_rule,
            ctx=self._context(),
            operator_summary=operator_summary,
            customer_name=customer_name,
            evidence=evidence,
        )
        minutes = self._service.confirmation_ttl // 60
        review = (
            " After the customer confirms, a colleague must approve it."
            if approval_rule is not None
            else ""
        )
        message = (
            f"Proposed, not done. It runs only after the customer confirms it, within"
            f" {minutes} minutes.{review}"
        )
        view = to_view(request, message)
        return ActionView(
            view.request_id,
            view.action,
            view.summary,
            view.status,
            view.message,
            expires=f"in {minutes} minutes",
        )

    async def confirm(self, request_id: uuid.UUID) -> ActionView:
        ctx = self._context()
        confirmation = await self._service.confirm(
            request_id,
            thread_id=self._thread_id,
            confirming_turn_id=self._turn_id,
            ctx=ctx,
        )
        return await self._settle(request_id, confirmation, ctx)

    async def decline(self, request_id: uuid.UUID) -> ActionView:
        confirmation = await self._service.decline(request_id, thread_id=self._thread_id)
        return await self._settle(request_id, confirmation, self._context())

    async def _settle(
        self, request_id: uuid.UUID, confirmation: Confirmation, ctx: AgentContext
    ) -> ActionView:
        if confirmation.refused is not None:
            message = _REFUSALS[confirmation.refused]
            if confirmation.request is not None and confirmation.refused == "not_waiting":
                message = f"{message} {outcome_text(confirmation.request)}"
            if confirmation.request is not None and confirmation.refused == "read_back_not_heard":
                request = confirmation.request
                return ActionView(
                    request.id, request.action, request.summary, "refused", message, read_again=True
                )
            return ActionView(request_id, "unknown", "", "refused", message)
        assert confirmation.request is not None  # noqa: S101 - set when not refused
        request = await self._service.advance(confirmation.request.id, ctx)
        return to_view(request)

    async def overview(self) -> list[ActionView]:
        async with self._service.sessions() as db:
            requests = list(
                await db.scalars(
                    select(ActionRequest)
                    .where(ActionRequest.thread_id == self._thread_id)
                    .order_by(ActionRequest.created_at.desc())
                    .limit(5)
                )
            )
        return [to_view(request) for request in reversed(requests)]
