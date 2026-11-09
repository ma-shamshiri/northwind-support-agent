"""One agent turn per customer message: run it, store its replies, answer retries.

Flow of POST /v1/threads/{id}/messages (the runner in runner.py calls `run` in the
background and publishes its events; see turn_events.py):

1. The customer message and a `running` turn are stored in one transaction
   (threads.create_user_message). A second message while a turn of the thread is
   running stores nothing and gets 409 `turn_in_progress`.
2. The agent runs outside any database transaction, within the turn deadline. If an
   earlier run of the thread was interrupted (crash, timeout), it is finished first,
   with the idempotency keys it already had; its outcome becomes a message of its own,
   shown before this turn's reply, so no side effect is ever invisible to the customer.
3. The replies are stored and the turn is marked completed or failed in one
   transaction. A failure or timeout stores a short apology and logs the cause; the
   customer never sees a stack trace.

A retry with the same client_message_id never runs the agent again: it returns the
stored replies, or 409 while the turn is still running. A turn still `running` long
after its deadline belongs to a process that died; a retry or the thread's next
message marks it failed with an apology. It is not re-run: M6 adds a lease so another
process can take such a turn over.
"""

import asyncio
import logging
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from sqlalchemy import ColumnElement, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext
from agent_core.events import AgentEvent, ReplyDelta
from agent_core.graph import Agent, TurnOutcome
from northwind_api.models import AgentTurn, Message, MessageRole, Thread, TurnStatus
from northwind_api.sessions import Principal

if TYPE_CHECKING:
    # Type only: state.py imports the runner, which imports this module.
    from northwind_api.state import AppState

logger = logging.getLogger(__name__)

APOLOGY = (
    "Sorry, something went wrong while I was handling that. If I had started an action,"
    " I'll confirm its status in my next reply."
)
# Marks the outcome of an interrupted earlier run, so the customer can tell it apart
# from the answer to the message they just sent.
RESUMED_PREFIX = "Before we continue, about your earlier message: "
RESUMED_WITHOUT_REPLY = (
    "Before we continue: I finished handling your earlier message but could not"
    " summarise the result. Please ask me to check its status."
)
# How long after the deadline a running turn is considered abandoned.
STALE_MARGIN = timedelta(seconds=30)


@dataclass(frozen=True)
class TurnView:
    user_message: Message
    replies: list[Message]
    # None for a message stored before M5, which no agent answered.
    turn_id: uuid.UUID | None
    status: TurnStatus | None

    @property
    def running(self) -> bool:
        return self.status == TurnStatus.RUNNING


# Receives a running turn's events, to publish them (runner.py).
Emit = Callable[[AgentEvent], Awaitable[None]]


def _stale_before(deadline_seconds: float) -> ColumnElement[Any]:
    return func.now() - (timedelta(seconds=deadline_seconds) + STALE_MARGIN)


def _assistant_message(
    thread_id: uuid.UUID,
    content: str,
    kind: str,
    outcome: TurnOutcome | None,
    citations: list[dict[str, str]] | None = None,
) -> Message:
    usage = outcome.usage if outcome is not None else None
    return Message(
        thread_id=thread_id,
        role=MessageRole.ASSISTANT,
        content=content,
        kind=kind,
        citations=citations,
        model=outcome.model if outcome is not None else None,
        input_tokens=usage["input_tokens"] if usage else None,
        output_tokens=usage["output_tokens"] if usage else None,
        embedding_tokens=usage["embedding_tokens"] if usage else None,
        # clock_timestamp, not now(): several replies written in one transaction must
        # keep their order, and now() is the same for the whole transaction.
        created_at=func.clock_timestamp(),
    )


async def expire_abandoned_turns(
    db: AsyncSession, thread_id: uuid.UUID, deadline_seconds: float
) -> None:
    """Marks running turns far past their deadline as failed, with an apology."""
    abandoned = list(
        await db.scalars(
            select(AgentTurn)
            .where(
                AgentTurn.thread_id == thread_id,
                AgentTurn.status == TurnStatus.RUNNING,
                AgentTurn.started_at < _stale_before(deadline_seconds),
            )
            .with_for_update(skip_locked=True)
        )
    )
    for turn in abandoned:
        apology = _assistant_message(thread_id, APOLOGY, "apology", None)
        db.add(apology)
        await db.flush()
        turn.status = TurnStatus.FAILED
        turn.error_code = "abandoned"
        turn.assistant_message_id = apology.id
        turn.finished_at = func.now()
        logger.warning("turn %s abandoned after its deadline", turn.id)
    await db.commit()


async def view(db: AsyncSession, user_message: Message) -> TurnView:
    """The stored replies to a customer message, for a retried request."""
    turn = await db.scalar(select(AgentTurn).where(AgentTurn.user_message_id == user_message.id))
    if turn is None:
        return TurnView(user_message, [], None, None)
    ids = [i for i in (turn.resumed_message_id, turn.assistant_message_id) if i is not None]
    replies = list(
        await db.scalars(
            select(Message).where(Message.id.in_(ids)).order_by(Message.created_at, Message.id)
        )
    )
    return TurnView(user_message, replies, turn.id, turn.status)


def context(state: "AppState", principal: Principal, thread_id: uuid.UUID) -> AgentContext:
    """The run context. The account comes from the authenticated session only."""
    if principal.backoffice_account_id is None or state.knowledge is None:
        raise RuntimeError("callers check the sandbox and the agent first")
    return AgentContext(
        thread_id=thread_id,
        account_id=principal.backoffice_account_id,
        backoffice=BackofficeClient(state.backoffice_http, state.settings.backoffice_agent_token),
        knowledge=state.knowledge,
        handoffs=state.handoffs,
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
    timeout_seconds: float,
    emit: Emit,
) -> TurnView:
    resumed: TurnOutcome | None = None
    outcome: TurnOutcome | None = None
    error: str | None = None
    try:
        async with asyncio.timeout(timeout_seconds):
            if await agent.unfinished(ctx):
                # Its activity is shown, its text is not: that reply becomes a
                # message of its own and arrives with the turn's final messages.
                resumed = await _consume(agent.stream(ctx, None), emit, reply_text=False)
            outcome = await _consume(agent.stream(ctx, user_message.content), emit, reply_text=True)
    except TimeoutError:
        error = "timeout"
        logger.warning("agent turn for message %s timed out", user_message.id)
    except Exception as exc:
        # The type only: messages can contain request details. The traceback goes
        # to the log, never to the customer.
        error = type(exc).__name__
        logger.exception("agent turn for message %s failed: %s", user_message.id, error)
    return await _store(db, ctx.thread_id, user_message, resumed, outcome, error)


async def _store(
    db: AsyncSession,
    thread_id: uuid.UUID,
    user_message: Message,
    resumed: TurnOutcome | None,
    outcome: TurnOutcome | None,
    error: str | None,
) -> TurnView:
    replies: list[Message] = []
    resumed_message: Message | None = None
    if resumed is not None:
        if resumed.reply is not None:
            resumed_message = _assistant_message(
                thread_id,
                RESUMED_PREFIX + resumed.reply["reply"],
                resumed.reply["kind"],
                resumed,
                resumed.reply["citations"] or None,
            )
        else:
            resumed_message = _assistant_message(
                thread_id, RESUMED_WITHOUT_REPLY, "apology", resumed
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
        )
        status = TurnStatus.COMPLETED
    else:
        # Failed, timed out, or the model stopped without a valid reply.
        reply = _assistant_message(thread_id, APOLOGY, "apology", outcome)
        status = TurnStatus.FAILED
        error = error or (outcome.stop_reason if outcome is not None else "unknown")
    db.add(reply)
    await db.flush()
    replies.append(reply)
    await db.execute(
        update(AgentTurn)
        .where(AgentTurn.user_message_id == user_message.id)
        .values(
            status=status,
            error_code=error,
            resumed_message_id=resumed_message.id if resumed_message is not None else None,
            assistant_message_id=reply.id,
            finished_at=func.now(),
        )
    )
    await db.execute(update(Thread).where(Thread.id == thread_id).values(updated_at=func.now()))
    await db.commit()
    for message in replies:
        await db.refresh(message)
    turn_id = await db.scalar(
        select(AgentTurn.id).where(AgentTurn.user_message_id == user_message.id)
    )
    return TurnView(user_message, replies, turn_id, status)
