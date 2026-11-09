"""Runs agent turns in the background and publishes their events.

A turn runs as an asyncio task owned by the runner, not by the HTTP request that
started it: a client that disconnects, reloads or loses its network never cancels a
turn. The client reads the turn's events from the buffer (turn_events.py), on the
request that started the turn or on a later one.
"""

import asyncio
import logging
import uuid

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core.context import AgentContext
from agent_core.events import AgentEvent, ReplyDelta, ToolActivity
from agent_core.graph import Agent
from northwind_api import turns
from northwind_api.models import Message
from northwind_api.turn_events import TurnEventBuffer, replies_payload

logger = logging.getLogger(__name__)


class TurnRunner:
    def __init__(
        self,
        *,
        agent: Agent,
        sessions: async_sessionmaker[AsyncSession],
        buffer: TurnEventBuffer,
        timeout_seconds: float,
    ) -> None:
        self._agent = agent
        self._sessions = sessions
        self._buffer = buffer
        self._timeout = timeout_seconds
        # Strong references: the event loop keeps only weak ones to tasks.
        self._tasks: dict[uuid.UUID, asyncio.Task[turns.TurnView]] = {}

    async def start(
        self, turn_id: uuid.UUID, ctx: AgentContext, user_message: Message
    ) -> asyncio.Task[turns.TurnView]:
        """Starts the turn. `turn.started` is buffered before this returns, so a reader
        that opens right after finds the stream."""
        await self._buffer.publish(
            turn_id,
            1,
            "turn.started",
            thread_id=str(ctx.thread_id),
            user_message_id=str(user_message.id),
        )
        task = asyncio.create_task(
            self._run(turn_id, 1, ctx, user_message), name=f"agent-turn-{turn_id}"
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

    async def _run(
        self, turn_id: uuid.UUID, attempt: int, ctx: AgentContext, user_message: Message
    ) -> turns.TurnView:
        async def emit(event: AgentEvent) -> None:
            if isinstance(event, ToolActivity):
                await self._buffer.publish(turn_id, attempt, "tool.activity", label=event.label)
            elif isinstance(event, ReplyDelta):
                await self._buffer.publish(turn_id, attempt, "reply.delta", text=event.text)

        try:
            async with self._sessions() as db:
                view = await turns.run(
                    db, self._agent, ctx, user_message, timeout_seconds=self._timeout, emit=emit
                )
        except Exception:
            # turns.run turns agent failures into an apology; this is a failure to
            # store one (for example the database is down). The turn stays running.
            logger.exception("turn %s could not be stored", turn_id)
            await self._buffer.publish(
                turn_id,
                attempt,
                "error",
                code="turn_not_stored",
                message="Something went wrong. Reload the conversation to see its state.",
            )
            raise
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
        return view

    async def close(self) -> None:
        """Cancels turns still running when the app stops."""
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
