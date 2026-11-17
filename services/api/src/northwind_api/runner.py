"""Runs agent turns in the background, holds their leases and publishes their events.

A turn runs as an asyncio task owned by the runner, not by the HTTP request that
started it: a client that disconnects, reloads or loses its network never cancels a
turn. The client reads the turn's events from the buffer (turn_events.py), on the
request that started the turn or on a later one.

Two kinds of turn share everything below: a message turn answers a customer message
with the agent; an action turn (milestone B) runs an action request that was
authorized outside any customer turn, by the confirmation button or an operator's
approval, and reports the outcome in the thread. An action turn starts only when the
thread has no running turn (the database allows one per thread); otherwise `kick`
starts it when the running turn ends.

Leases (leases.py). While a turn runs, a heartbeat renews its lease every third of
the lease time. If this process cannot renew it for half the lease time, it stops the
turn itself: a takeover is only possible once the full lease time has passed since
the last renewal, so the old process has stopped before a new one can start. Every
write a turn sends is also preceded by a check that the lease is still held
(AgentContext.before_write), and only the current attempt may store the outcome.

Takeover. A request about a running turn whose lease has expired (a reconnecting
client, a retried message, the thread's next message) calls `take_over_if_expired`.
One request wins the atomic takeover; it publishes `turn.restarted` and runs the turn
again from its checkpoint, with the same idempotency keys, so a write that already
happened is replayed by the backoffice, not repeated. After MAX_ATTEMPTS, or once a
turn is older than ABANDON_AFTER_TIMEOUTS turn timeouts, the turn is ended with the
apology instead.

Shutdown. `shutdown` refuses new turns, gives running ones a bounded time to finish,
then stops the rest and releases their leases, so another process can take them over
at once instead of waiting for the leases to run out.
"""

import asyncio
import contextlib
import dataclasses
import logging
import os
import socket
import time
import uuid
from collections.abc import Awaitable, Callable
from datetime import timedelta

from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.trace import Link, Span, StatusCode
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core.context import AgentContext
from agent_core.events import AgentEvent, ReplyDelta, ToolActivity
from agent_core.graph import Agent
from northwind_api import leases, turns
from northwind_api.action_service import ActionService
from northwind_api.actions import READY
from northwind_api.leases import LeaseLostError
from northwind_api.models import (
    ActionRequest,
    AgentTurn,
    Message,
    Thread,
    TurnStatus,
    TurnTrigger,
    User,
)
from northwind_api.turn_events import TurnEventBuffer, replies_payload
from northwind_observability import metrics
from northwind_observability.telemetry import context_from, current_carrier

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("northwind_api")

MAX_ATTEMPTS = 3
ABANDON_AFTER_TIMEOUTS = 3

# Builds a turn's context from the thread's ID and its owner's backoffice account.
ContextFactory = Callable[[uuid.UUID, uuid.UUID], AgentContext]
# What a turn does once its lease, heartbeat and context are in place.
Work = Callable[[AsyncSession, AgentContext, int, turns.Emit], Awaitable[turns.TurnView]]


class ShuttingDownError(Exception):
    """The process is stopping and starts no new turns."""


def process_name() -> str:
    """A lease owner name that is unique per process and readable in the database."""
    return f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"


class TurnRunner:
    def __init__(
        self,
        *,
        agent: Agent,
        sessions: async_sessionmaker[AsyncSession],
        buffer: TurnEventBuffer,
        context_for: ContextFactory,
        timeout_seconds: float,
        lease_seconds: float,
        actions: ActionService | None = None,
        owner: str | None = None,
    ) -> None:
        self._agent = agent
        self._actions = actions
        self._sessions = sessions
        self._buffer = buffer
        self._context_for = context_for
        self._timeout = timeout_seconds
        self.lease_seconds = lease_seconds
        self.owner = owner or process_name()
        self._draining = False
        # Strong references: the event loop keeps only weak ones to tasks.
        self._tasks: dict[uuid.UUID, asyncio.Task[turns.TurnView]] = {}

    @property
    def draining(self) -> bool:
        return self._draining

    def runs(self, turn_id: uuid.UUID) -> bool:
        return turn_id in self._tasks

    # --- Starting turns -----------------------------------------------------------

    async def start(
        self, turn_id: uuid.UUID, ctx: AgentContext, user_message: Message
    ) -> asyncio.Task[turns.TurnView]:
        """Starts a new message turn, whose lease this process already holds (attempt
        1). `turn.started` is buffered before this returns, so a reader that opens
        right after finds the stream."""
        if self._draining:
            raise ShuttingDownError
        await self._buffer.publish(
            turn_id,
            1,
            "turn.started",
            thread_id=str(ctx.thread_id),
            user_message_id=str(user_message.id),
            trigger="message",
        )
        await self._buffer.publish_thread(
            ctx.thread_id, "turn.started", turn_id=str(turn_id), trigger="message"
        )
        return self._launch(turn_id, 1, ctx, self._message_work(turn_id, user_message), "message")

    async def start_action(self, thread_id: uuid.UUID, request_id: uuid.UUID) -> uuid.UUID | None:
        """Starts an action turn for an authorized request. None if the thread is busy
        (the running turn's end starts it, see `kick`), the request is not authorized
        any more, or the process is stopping."""
        if self._draining or self._actions is None:
            return None
        async with self._sessions() as db:
            request = await db.scalar(
                select(ActionRequest).where(
                    ActionRequest.id == request_id, ActionRequest.thread_id == thread_id
                )
            )
            if request is None or request.status not in READY:
                return None
            turn = AgentTurn(
                id=uuid.uuid4(),
                thread_id=thread_id,
                trigger=TurnTrigger.ACTION,
                action_request_id=request_id,
                status=TurnStatus.RUNNING,
                lease_owner=self.owner,
                lease_expires_at=leases.expires(self.lease_seconds),
                attempt=1,
                trace_context=current_carrier() or None,
            )
            db.add(turn)
            try:
                await db.commit()
            except IntegrityError:
                # Another turn of the thread is running.
                await db.rollback()
                return None
            account_id = request.account_id
        await self._buffer.publish(
            turn.id,
            1,
            "turn.started",
            thread_id=str(thread_id),
            action_request_id=str(request_id),
            trigger="action",
        )
        await self._buffer.publish_thread(
            thread_id,
            "turn.started",
            turn_id=str(turn.id),
            trigger="action",
            action_request_id=str(request_id),
        )
        ctx = self._context_for(thread_id, account_id)
        self._launch(turn.id, 1, ctx, self._action_work(turn.id, request_id), "action")
        return turn.id

    async def kick(self, thread_id: uuid.UUID) -> uuid.UUID | None:
        """Starts the thread's oldest authorized request that has not run yet, if the
        thread is free. Safe to call at any time: an executed request is never run
        again, and the database refuses a second running turn."""
        async with self._sessions() as db:
            request_id = await db.scalar(
                select(ActionRequest.id)
                .where(ActionRequest.thread_id == thread_id, ActionRequest.status.in_(READY))
                .order_by(ActionRequest.updated_at)
                .limit(1)
            )
        if request_id is None:
            return None
        return await self.start_action(thread_id, request_id)

    def _message_work(self, turn_id: uuid.UUID, user_message: Message) -> Work:
        async def work(
            db: AsyncSession, ctx: AgentContext, attempt: int, emit: turns.Emit
        ) -> turns.TurnView:
            return await turns.run(
                db,
                self._agent,
                ctx,
                user_message,
                turn_id=turn_id,
                attempt=attempt,
                timeout_seconds=self._timeout,
                emit=emit,
            )

        return work

    def _action_work(self, turn_id: uuid.UUID, request_id: uuid.UUID) -> Work:
        async def work(
            db: AsyncSession, ctx: AgentContext, attempt: int, emit: turns.Emit
        ) -> turns.TurnView:
            assert self._actions is not None  # noqa: S101 - checked when started
            await emit(ToolActivity("Carrying out your request"))
            return await turns.run_action(
                db,
                self._actions,
                ctx,
                turn_id=turn_id,
                request_id=request_id,
                attempt=attempt,
                timeout_seconds=self._timeout,
            )

        return work

    # --- Taking over ---------------------------------------------------------------

    async def take_over_if_expired(self, turn_id: uuid.UUID) -> bool:
        """Takes the turn over if it is running and its lease has expired. True if this
        process now runs it (or already did)."""
        if self.runs(turn_id):
            return True
        if self._draining:
            return False
        async with self._sessions() as db:
            attempt = await leases.take_over(db, turn_id, self.owner, self.lease_seconds)
            if attempt is None:
                return False
            row = (
                await db.execute(
                    select(AgentTurn, Message, User.backoffice_account_id)
                    .outerjoin(Message, Message.id == AgentTurn.user_message_id)
                    .join(Thread, Thread.id == AgentTurn.thread_id)
                    .join(User, User.id == Thread.owner_id)
                    .where(AgentTurn.id == turn_id)
                )
            ).one()
            turn, message, account_id = row
            age = await db.scalar(select(func.now() - turn.started_at))
            await db.commit()
        logger.warning("turn %s taken over as attempt %s", turn_id, attempt)
        await self._buffer.publish(turn_id, attempt, "turn.restarted", reason="takeover")
        too_old = age is not None and age > timedelta(
            seconds=self._timeout * ABANDON_AFTER_TIMEOUTS
        )
        if attempt > MAX_ATTEMPTS or too_old or account_id is None:
            await self._abandon(turn, attempt, message)
            return True
        if turn.trigger == TurnTrigger.ACTION and turn.action_request_id is not None:
            work = self._action_work(turn_id, turn.action_request_id)
        elif message is not None:
            work = self._message_work(turn_id, message)
        else:  # unreachable: the database ties each trigger to its source
            await self._abandon(turn, attempt, None)
            return True
        self._launch(
            turn_id,
            attempt,
            self._context_for(turn.thread_id, account_id),
            work,
            turn.trigger.value,
            # The takeover joins the trace of the request that created the turn; the
            # request that took it over is linked from the attempt's span.
            parent=context_from(turn.trace_context),
        )
        return True

    # --- Running -------------------------------------------------------------------

    def _launch(
        self,
        turn_id: uuid.UUID,
        attempt: int,
        ctx: AgentContext,
        work: Work,
        trigger: str,
        parent: Context | None = None,
    ) -> asyncio.Task[turns.TurnView]:
        """Runs the turn in a task of its own, inside an `agent.turn` span. Without
        `parent`, the span is a child of the current span: the request that started
        the turn (asyncio copies the context into the task)."""
        links = []
        if parent is not None:
            current = trace.get_current_span().get_span_context()
            if current.is_valid:
                links.append(Link(current))
        span = tracer.start_span(
            "agent.turn",
            context=parent,
            links=links,
            attributes={
                "northwind.turn.id": str(turn_id),
                "northwind.turn.attempt": attempt,
                "northwind.turn.trigger": trigger,
                "northwind.thread.id": str(ctx.thread_id),
            },
        )
        task = asyncio.create_task(
            self._traced_run(span, turn_id, attempt, ctx, work, trigger),
            name=f"agent-turn-{turn_id}",
        )
        self._tasks[turn_id] = task
        task.add_done_callback(lambda done: self._finished(turn_id, done))
        return task

    def _finished(self, turn_id: uuid.UUID, task: asyncio.Task[turns.TurnView]) -> None:
        self._tasks.pop(turn_id, None)
        if not task.cancelled():
            # Marks a failure as retrieved (it was logged in _run), so asyncio does not
            # log it again as "never retrieved".
            task.exception()

    async def _abandon(self, turn: AgentTurn, attempt: int, message: Message | None) -> None:
        logger.warning("turn %s abandoned after %s attempts", turn.id, attempt)
        try:
            async with self._sessions() as db:
                view = await turns.abandon(db, turn, attempt, message)
        except LeaseLostError:
            return
        await self._completed(turn.id, turn.thread_id, attempt, view)

    async def _traced_run(
        self,
        span: Span,
        turn_id: uuid.UUID,
        attempt: int,
        ctx: AgentContext,
        work: Work,
        trigger: str,
    ) -> turns.TurnView:
        started = time.monotonic()
        outcome = "error"
        try:
            with trace.use_span(span, end_on_exit=True):
                view = await self._run(turn_id, attempt, ctx, work, trigger, started)
                apology = any(reply.kind == "apology" for reply in view.replies)
                # refused: a limit stopped it (budget, kill switch); not counted against
                # the success SLO, so its alerts mean something broke.
                outcome = "refused" if view.refused else "failed" if apology else "completed"
                span.set_attribute(
                    "northwind.turn.status", view.status.value if view.status else ""
                )
                span.set_attribute("northwind.turn.apology", apology)
                if apology and not view.refused:
                    # The customer got the apology instead of an answer: a failed turn.
                    span.set_status(StatusCode.ERROR, "apology")
                return view
        except LeaseLostError:
            outcome = "lease_lost"
            raise
        except asyncio.CancelledError:
            outcome = "cancelled"
            raise
        finally:
            labels = {"trigger": trigger, "outcome": outcome}
            metrics.turns.add(1, labels)
            metrics.turn_duration.record(time.monotonic() - started, labels)

    async def _run(
        self,
        turn_id: uuid.UUID,
        attempt: int,
        ctx: AgentContext,
        work: Work,
        trigger: str,
        started: float,
    ) -> turns.TurnView:
        first_text = True

        async def emit(event: AgentEvent) -> None:
            nonlocal first_text
            if isinstance(event, ToolActivity):
                await self._buffer.publish(turn_id, attempt, "tool.activity", label=event.label)
            elif isinstance(event, ReplyDelta):
                if first_text:
                    first_text = False
                    elapsed = time.monotonic() - started
                    metrics.time_to_first_token.record(elapsed, {"trigger": trigger})
                    # Also on the turn's span, so one trace shows it (the histogram
                    # alone cannot be joined to a turn).
                    trace.get_current_span().set_attribute(
                        "northwind.turn.time_to_first_text_ms", round(elapsed * 1000)
                    )
                await self._buffer.publish(turn_id, attempt, "reply.delta", text=event.text)

        async def before_write() -> None:
            async with self._sessions() as db:
                if not await leases.holds(db, turn_id, self.owner, attempt):
                    raise LeaseLostError

        ctx = dataclasses.replace(ctx, before_write=before_write)
        if self._actions is not None:
            # The port knows this turn's ID from the turn row; the action graph runs
            # with the same context, so its write is fenced by this turn's lease too.
            bound: list[AgentContext] = []
            port = self._actions.for_turn(
                thread_id=ctx.thread_id,
                account_id=ctx.account_id,
                turn_id=turn_id,
                context=lambda: bound[0],
            )
            ctx = dataclasses.replace(ctx, actions=port)
            bound.append(ctx)

        current = asyncio.current_task()
        assert current is not None  # noqa: S101 - always set inside a task
        lost = asyncio.Event()
        heartbeat = asyncio.create_task(self._heartbeat(turn_id, attempt, current, lost))
        try:
            async with self._sessions() as db:
                view = await work(db, ctx, attempt, emit)
        except LeaseLostError:
            # The new attempt publishes the turn's events from here on.
            logger.warning("turn %s attempt %s lost its lease", turn_id, attempt)
            raise
        except asyncio.CancelledError:
            if not lost.is_set():
                # Stopped by shutdown: let another process take over right away.
                with contextlib.suppress(Exception):
                    async with self._sessions() as db:
                        await leases.release(db, turn_id, self.owner, attempt)
            raise
        except Exception:
            # The work turns agent failures into an apology; this is a failure to
            # store one (for example the database is down). The turn stays running,
            # and its lease will expire for another process to take over.
            logger.exception("turn %s could not be stored", turn_id)
            await self._buffer.publish(
                turn_id,
                attempt,
                "error",
                code="turn_not_stored",
                message="Something went wrong. Reload the conversation to see its state.",
            )
            raise
        finally:
            heartbeat.cancel()
        await self._completed(turn_id, ctx.thread_id, attempt, view)
        return view

    async def _completed(
        self, turn_id: uuid.UUID, thread_id: uuid.UUID, attempt: int, view: turns.TurnView
    ) -> None:
        for reply in view.replies:
            if reply.citations:
                await self._buffer.publish(
                    turn_id,
                    attempt,
                    "reply.citations",
                    message_id=str(reply.id),
                    citations=reply.citations,
                )
        await self._buffer.publish(
            turn_id,
            attempt,
            "turn.completed",
            status=view.status.value if view.status else "failed",
            replies=replies_payload(view.replies),
        )
        await self._buffer.publish_thread(thread_id, "turn.completed", turn_id=str(turn_id))
        if not self._draining:
            # A request authorized while this turn ran (button, operator) runs now.
            try:
                await self.kick(thread_id)
            except Exception:
                logger.exception("could not start the next action of thread %s", thread_id)

    async def _heartbeat(
        self, turn_id: uuid.UUID, attempt: int, work: asyncio.Task[object], lost: asyncio.Event
    ) -> None:
        loop = asyncio.get_running_loop()
        # Measured from when a renewal was sent, before the database applied it, so
        # this process always stops before the lease it last renewed can expire.
        held_until = loop.time() + self.lease_seconds / 2
        while True:
            await asyncio.sleep(self.lease_seconds / 3)
            sent = loop.time()
            try:
                async with self._sessions() as db:
                    renewed: bool | None = await leases.renew(
                        db, turn_id, self.owner, attempt, self.lease_seconds
                    )
                    if renewed is False and await leases.finished_by(
                        db, turn_id, self.owner, attempt
                    ):
                        # The work stored the turn between two renewals and is about
                        # to publish `turn.completed`: cancelling it now would leave
                        # the client waiting for an end that never comes.
                        return
            except Exception:
                logger.warning("turn %s: could not renew its lease", turn_id)
                renewed = None
            if renewed:
                held_until = sent + self.lease_seconds / 2
                continue
            if renewed is False or loop.time() >= held_until:
                logger.warning("turn %s attempt %s stopped: lease lost", turn_id, attempt)
                lost.set()
                work.cancel()
                return

    async def shutdown(self, grace_seconds: float) -> None:
        """Refuses new turns, waits up to `grace_seconds` for running ones, then stops
        the rest and releases their leases."""
        self._draining = True
        tasks = list(self._tasks.values())
        if not tasks:
            return
        logger.info("waiting up to %ss for %s running turns", grace_seconds, len(tasks))
        _, pending = await asyncio.wait(tasks, timeout=grace_seconds)
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        if pending:
            logger.warning("stopped %s turns at shutdown; leases released", len(pending))
