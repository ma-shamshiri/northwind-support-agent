"""One agent turn per customer message: run it, store its replies, answer retries.

Flow of POST /v1/threads/{id}/messages (the runner in runner.py calls `run` in the
background and publishes its events; see turn_events.py):

1. The customer message and a `running` turn, with its lease held by this process,
   are stored in one transaction (threads.create_user_message). A second message while
   a turn of the thread is running stores nothing and gets 409 `turn_in_progress`.
2. The agent runs outside any database transaction, within the turn deadline. If an
   earlier run of the thread was interrupted (crash, timeout), it is finished first,
   with the idempotency keys it already had; its outcome becomes a message of its own,
   shown before this turn's reply, so no side effect is ever invisible to the customer.
3. The replies are stored and the turn is marked completed or failed in one
   transaction, but only by the turn's current attempt (leases.py). A failure or
   timeout stores a short apology and logs the cause; the customer never sees a stack
   trace.

A retry with the same client_message_id never runs the agent again. If the process
running a turn died, its lease runs out and another process takes the turn over
(runner.py): `run` then continues the checkpointed run of this message, or stores the
outcome of a run that had already finished, instead of starting a new one.
"""

import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, replace
from decimal import Decimal
from typing import TYPE_CHECKING

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_core import resilience
from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext, ModelCallRefusedError
from agent_core.events import AgentEvent, ReplyDelta
from agent_core.graph import Agent, TurnOutcome
from northwind_api import actions
from northwind_api.action_service import report_message
from northwind_api.leases import LeaseLostError
from northwind_api.limits import TurnBudget
from northwind_api.models import (
    ActionRequest,
    AgentTurn,
    Message,
    MessageRole,
    Thread,
    TurnStatus,
)
from northwind_api.sessions import Principal

if TYPE_CHECKING:
    # Type only: state.py imports the runner, which imports this module.
    from northwind_api.action_service import ActionService
    from northwind_api.state import AppState

logger = logging.getLogger(__name__)

APOLOGY = (
    "Sorry, something went wrong while I was handling that. If I had started an action,"
    " I'll confirm its status in my next reply."
)
# Marks the outcome of an interrupted earlier run, so the customer can tell it apart
# from the answer to the message they just sent.
# Instead of the apology when a limit stopped the turn: there is nothing to retry soon.
# It claims nothing about actions: one confirmed earlier in the same turn may have run.
LIMIT_REPLY = (
    "I can't continue right now: this demo has reached its usage limit. Please try"
    " again later. If I had started an action, its status will show in this conversation."
)
LIMIT_ERRORS = frozenset({"token_budget", "spending_paused"})
RESUMED_PREFIX = "Before we continue, about your earlier message: "
RESUMED_WITHOUT_REPLY = (
    "Before we continue: I finished handling your earlier message but could not"
    " summarise the result. Please ask me to check its status."
)


@dataclass(frozen=True)
class TurnView:
    # None for an action turn, which answers no customer message.
    user_message: Message | None
    replies: list[Message]
    # None for a message stored before M5, which no agent answered.
    turn_id: uuid.UUID | None
    status: TurnStatus | None
    # Why the turn failed (agent_turns.error_code), None if it did not.
    error_code: str | None = None

    @property
    def running(self) -> bool:
        return self.status == TurnStatus.RUNNING

    @property
    def refused(self) -> bool:
        """Stopped by a token budget or the kill switch: a limit doing its job, not a
        failure. Kept apart in the metrics and the success SLO."""
        return self.error_code in LIMIT_ERRORS


# Receives a running turn's events, to publish them (runner.py).
Emit = Callable[[AgentEvent], Awaitable[None]]


def _assistant_message(
    thread_id: uuid.UUID,
    content: str,
    kind: str,
    outcome: TurnOutcome | None,
    citations: list[dict[str, str]] | None = None,
    action_request_id: str | None = None,
    channel: str = "text",
) -> Message:
    usage = outcome.usage if outcome is not None else None
    return Message(
        thread_id=thread_id,
        role=MessageRole.ASSISTANT,
        content=content,
        channel=channel,
        kind=kind,
        citations=citations,
        action_request_id=uuid.UUID(action_request_id) if action_request_id else None,
        model=outcome.model if outcome is not None else None,
        input_tokens=usage["input_tokens"] if usage else None,
        output_tokens=usage["output_tokens"] if usage else None,
        embedding_tokens=usage["embedding_tokens"] if usage else None,
        cached_input_tokens=usage["cached_input_tokens"] if usage else None,
        cost_usd=Decimal(f"{usage['cost_usd']:.6f}") if usage else None,
        # clock_timestamp, not now(): several replies written in one transaction must
        # keep their order, and now() is the same for the whole transaction.
        created_at=func.clock_timestamp(),
    )


async def view(db: AsyncSession, user_message: Message) -> TurnView:
    """The stored replies to a customer message, for a retried request. Always read
    from the database: another session may have finished the turn since this one
    loaded it."""
    turn = await db.scalar(
        select(AgentTurn)
        .where(AgentTurn.user_message_id == user_message.id)
        .execution_options(populate_existing=True)
    )
    if turn is None:
        return TurnView(user_message, [], None, None)
    ids = [i for i in (turn.resumed_message_id, turn.assistant_message_id) if i is not None]
    replies = list(
        await db.scalars(
            select(Message).where(Message.id.in_(ids)).order_by(Message.created_at, Message.id)
        )
    )
    return TurnView(user_message, replies, turn.id, turn.status, turn.error_code)


async def heard_note(db: AsyncSession, user_message: Message) -> str | None:
    """For a spoken message after an interrupted spoken reply: what the customer heard
    of it, so the model does not assume they heard the rest (ADR 0009)."""
    if user_message.channel != "voice":
        return None
    previous = await db.scalar(
        select(Message)
        .where(
            Message.thread_id == user_message.thread_id,
            Message.role == MessageRole.ASSISTANT,
            Message.created_at < user_message.created_at,
        )
        .order_by(Message.created_at.desc(), Message.id.desc())
        .limit(1)
    )
    if previous is None or previous.channel != "voice" or not previous.interrupted:
        return None
    heard = previous.spoken_content or ""
    return (
        "The customer talked over your previous reply: they heard only"
        f' "{heard}". Treat anything after that as not said.'
    )


def context(
    state: "AppState",
    principal: Principal,
    thread_id: uuid.UUID,
    client_ip: str | None = None,
) -> AgentContext:
    """The run context. The account comes from the authenticated session only; the
    turn's model calls are charged to the session and the client's IP."""
    if principal.backoffice_account_id is None:
        raise RuntimeError("callers check the sandbox first")
    return context_for_account(
        state,
        principal.backoffice_account_id,
        thread_id,
        TurnBudget(state.limits, principal.session_id, client_ip),
    )


def context_for_account(
    state: "AppState",
    account_id: uuid.UUID,
    thread_id: uuid.UUID,
    budget: TurnBudget | None = None,
) -> AgentContext:
    """The run context for the account of the thread's owner, read by the caller from
    the owner's user row (a takeover may be triggered by an operator's request, whose
    own session has no account). Without `budget`, only the spending kill switch
    applies: a takeover knows no client."""
    if state.knowledge is None:
        raise RuntimeError("callers check the agent first")
    return AgentContext(
        thread_id=thread_id,
        account_id=account_id,
        backoffice=BackofficeClient(
            state.backoffice_http,
            state.settings.backoffice_agent_token,
            breaker=state.backoffice_breaker,
        ),
        knowledge=state.knowledge,
        handoffs=state.handoffs,
        budget=budget or TurnBudget(state.limits),
    )


async def _consume(
    items: AsyncIterator[AgentEvent | TurnOutcome], emit: Emit, *, reply_text: bool
) -> TurnOutcome:
    async for item in items:
        if isinstance(item, TurnOutcome):
            return item
        if isinstance(item, ReplyDelta) and not reply_text:
            continue
        await emit(item)
    raise RuntimeError("the turn ended without an outcome")


async def run(
    db: AsyncSession,
    agent: Agent,
    ctx: AgentContext,
    user_message: Message,
    *,
    turn_id: uuid.UUID,
    attempt: int,
    timeout_seconds: float,
    emit: Emit,
) -> TurnView:
    """Runs the turn and stores its replies. Raises LeaseLostError, storing nothing,
    if another attempt took the turn over meanwhile."""
    resumed: TurnOutcome | None = None
    outcome: TurnOutcome | None = None
    error: str | None = None
    mine = str(user_message.id)
    # From the stored message, so a takeover (whose context comes from the account,
    # not a session) answers on the same channel.
    ctx = replace(ctx, channel=user_message.channel, heard_note=await heard_note(db, user_message))
    try:
        # The deadline shortens every call inside to what the turn has left.
        async with resilience.turn_deadline(timeout_seconds):
            if await agent.unfinished(ctx):
                if await agent.turn_message_id(ctx) == mine:
                    # A takeover: this message's own run stopped mid-turn.
                    outcome = await _consume(agent.stream(ctx, None), emit, reply_text=True)
                else:
                    # An earlier message's run. Its activity is shown, its text is not:
                    # that reply becomes a message of its own and arrives with the
                    # turn's final messages.
                    resumed = await _consume(agent.stream(ctx, None), emit, reply_text=False)
            elif await agent.turn_message_id(ctx) == mine:
                # A takeover after the run finished but before its reply was stored.
                outcome = await agent.finished(ctx)
            if outcome is None:
                outcome = await _consume(
                    agent.stream(ctx, user_message.content, message_id=mine),
                    emit,
                    reply_text=True,
                )
    except LeaseLostError:
        raise
    except ModelCallRefusedError as exc:
        # A token budget ran out or spending was paused while the turn ran.
        error = exc.reason
        logger.warning("agent turn for message %s stopped: %s", user_message.id, exc.reason)
    except TimeoutError:
        error = "timeout"
        logger.warning("agent turn for message %s timed out", user_message.id)
    except Exception as exc:
        # The type only: messages can contain request details. The traceback goes
        # to the log, never to the customer.
        error = type(exc).__name__
        logger.exception("agent turn for message %s failed: %s", user_message.id, error)
    return await _store(db, ctx.thread_id, turn_id, user_message, attempt, resumed, outcome, error)


async def run_action(
    db: AsyncSession,
    service: "ActionService",
    ctx: AgentContext,
    *,
    turn_id: uuid.UUID,
    request_id: uuid.UUID,
    attempt: int,
    timeout_seconds: float,
) -> TurnView:
    """Runs an authorized request in a background turn and reports what happened in
    the thread. Raises LeaseLostError, storing nothing, if another attempt took over."""
    request: ActionRequest | None = None
    error: str | None = None
    try:
        # The deadline shortens every call inside to what the turn has left.
        async with resilience.turn_deadline(timeout_seconds):
            request = await service.advance(request_id, ctx)
    except LeaseLostError:
        raise
    except TimeoutError:
        error = "timeout"
        logger.warning("action turn %s timed out", turn_id)
    except Exception as exc:
        error = type(exc).__name__
        logger.exception("action turn %s failed: %s", turn_id, error)
    if request is None:
        request = await actions.get(db, request_id)
    reply = (
        report_message(request)
        if request is not None
        else _assistant_message(ctx.thread_id, APOLOGY, "apology", None)
    )
    db.add(reply)
    await db.flush()
    status = TurnStatus.FAILED if error else TurnStatus.COMPLETED
    return await _finish(db, ctx.thread_id, turn_id, attempt, None, [reply], status, error, None)


async def abandon(
    db: AsyncSession, turn: AgentTurn, attempt: int, user_message: Message | None
) -> TurnView:
    """Ends a turn that was taken over too often or too late, with the apology instead
    of running it again (runner.py). An action turn reports the request's status."""
    if user_message is None and turn.action_request_id is not None:
        request = await actions.get(db, turn.action_request_id)
        if request is not None:
            reply = report_message(request)
            db.add(reply)
            await db.flush()
            return await _finish(
                db,
                turn.thread_id,
                turn.id,
                attempt,
                None,
                [reply],
                TurnStatus.FAILED,
                "abandoned",
                None,
            )
    return await _store(db, turn.thread_id, turn.id, user_message, attempt, None, None, "abandoned")


async def _store(
    db: AsyncSession,
    thread_id: uuid.UUID,
    turn_id: uuid.UUID,
    user_message: Message | None,
    attempt: int,
    resumed: TurnOutcome | None,
    outcome: TurnOutcome | None,
    error: str | None,
) -> TurnView:
    replies: list[Message] = []
    resumed_message: Message | None = None
    # A spoken question gets a spoken answer: the replies take the turn's channel.
    channel = user_message.channel if user_message is not None else "text"
    if resumed is not None:
        if resumed.reply is not None:
            resumed_message = _assistant_message(
                thread_id,
                RESUMED_PREFIX + resumed.reply["reply"],
                resumed.reply["kind"],
                resumed,
                resumed.reply["citations"] or None,
                resumed.reply.get("action_request_id"),
                channel,
            )
        else:
            resumed_message = _assistant_message(
                thread_id, RESUMED_WITHOUT_REPLY, "apology", resumed, channel=channel
            )
        db.add(resumed_message)
        await db.flush()
        replies.append(resumed_message)
    if outcome is not None and outcome.reply is not None:
        reply = _assistant_message(
            thread_id,
            outcome.reply["reply"],
            outcome.reply["kind"],
            outcome,
            outcome.reply["citations"] or None,
            outcome.reply.get("action_request_id"),
            channel,
        )
        status = TurnStatus.COMPLETED
    else:
        # Failed, timed out, abandoned, or the model stopped without a valid reply.
        limited = error in LIMIT_ERRORS
        reply = _assistant_message(
            thread_id, LIMIT_REPLY if limited else APOLOGY, "apology", outcome, channel=channel
        )
        status = TurnStatus.FAILED
        error = error or (outcome.stop_reason if outcome is not None else "unknown")
    db.add(reply)
    await db.flush()
    replies.append(reply)
    return await _finish(
        db, thread_id, turn_id, attempt, user_message, replies, status, error, resumed_message
    )


async def _finish(
    db: AsyncSession,
    thread_id: uuid.UUID,
    turn_id: uuid.UUID,
    attempt: int,
    user_message: Message | None,
    replies: list[Message],
    status: TurnStatus,
    error: str | None,
    resumed_message: Message | None,
) -> TurnView:
    # Fenced by the attempt: if another process took the turn over, its row says a
    # later attempt, nothing matches, and the replies above are rolled back.
    stored = await db.scalar(
        update(AgentTurn)
        .where(
            AgentTurn.id == turn_id,
            AgentTurn.status == TurnStatus.RUNNING,
            AgentTurn.attempt == attempt,
        )
        .values(
            status=status,
            error_code=error,
            resumed_message_id=resumed_message.id if resumed_message is not None else None,
            assistant_message_id=replies[-1].id,
            finished_at=func.now(),
            lease_expires_at=None,
        )
        .returning(AgentTurn.id)
    )
    if stored is None:
        await db.rollback()
        raise LeaseLostError
    await db.execute(update(Thread).where(Thread.id == thread_id).values(updated_at=func.now()))
    await db.commit()
    for message in replies:
        await db.refresh(message)
    return TurnView(user_message, replies, turn_id, status, error)
