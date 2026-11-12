"""The events of a turn: buffered in Redis, read back as Server-Sent Events.

A turn's runner publishes every event to a Redis stream (`turn-events:<turn_id>`).
Clients read that stream through the API, live or after reconnecting with
`Last-Event-ID`, so a dropped connection loses nothing while the buffer exists. The
event ID is the Redis stream entry ID: unique, increasing, and directly usable as the
position to continue from.

Redis holds nothing irreplaceable. If the buffer is missing (expired, or Redis lost
its data), the reader falls back to Postgres: it waits until the turn is finished and
sends one `turn.completed` built from the stored messages. The client then shows the
final reply without the streamed steps.

Event types and data (every event also carries `turn_id` and `attempt`):

- turn.started      thread_id, trigger ("message" or "action"), user_message_id or
                    action_request_id
- tool.activity     label: a customer-safe description, never a tool name
- reply.delta       text: more of the reply being written
- reply.citations   message_id, citations: the validated sources of the reply
- turn.restarted    reason: another process took over the turn; discard the draft
- turn.completed    status ("completed" or "failed"), replies: the stored messages,
                    which replace whatever the client showed from earlier events
- error             code, message

Thread events (milestone B). A thread also has a stream (`thread-events:<thread_id>`)
that announces what happens in it outside the customer's own requests: a background
turn starting or ending, or a message added by a decision (an operator's rejection,
an expiry). A client keeps it open while the conversation is on screen and follows
the announced turn, or reloads the messages. Types: turn.started (turn_id, trigger,
action_request_id), turn.completed (turn_id), messages.changed (action_request_id,
status). Losing it loses nothing: the messages are in Postgres.
"""

import asyncio
import json
import logging
import re
import uuid
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Literal, cast

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api.models import AgentTurn, Message, TurnStatus
from northwind_api.schemas import MessageOut
from northwind_observability.metrics import record_degraded

logger = logging.getLogger(__name__)

EventType = Literal[
    "turn.started",
    "tool.activity",
    "reply.delta",
    "reply.citations",
    "turn.restarted",
    "turn.completed",
    "error",
]
TERMINAL: frozenset[str] = frozenset({"turn.completed", "error"})
# A stream that starts with neither was recreated after its beginning was lost.
STARTS: frozenset[str] = frozenset({"turn.started", "turn.restarted"})
# The ID of the one event built from Postgres when the buffer is gone.
FALLBACK_ID = "pg-final"
_STREAM_ID = re.compile(r"[0-9]+-[0-9]+")
# Bounds one turn's buffer even if a model produced a very long stream.
MAX_EVENTS = 5000


@dataclass(frozen=True)
class TurnEvent:
    id: str
    type: str
    data: dict[str, Any]

    def encode(self) -> bytes:
        payload = json.dumps(self.data, separators=(",", ":"), ensure_ascii=False)
        return f"id: {self.id}\nevent: {self.type}\ndata: {payload}\n\n".encode()


PING = b": ping\n\n"


def stream_key(turn_id: uuid.UUID) -> str:
    return f"turn-events:{turn_id}"


def thread_key(thread_id: uuid.UUID) -> str:
    return f"thread-events:{thread_id}"


ThreadEventType = Literal["turn.started", "turn.completed", "messages.changed"]
# Thread events are announcements, few per conversation.
MAX_THREAD_EVENTS = 1000


def valid_last_event_id(value: str | None) -> str | None:
    """A Last-Event-ID worth continuing from; anything else replays from the start."""
    return value if value is not None and _STREAM_ID.fullmatch(value) else None


def replies_payload(replies: list[Message]) -> list[dict[str, Any]]:
    return [MessageOut.model_validate(m).model_dump(mode="json") for m in replies]


class TurnEventBuffer:
    def __init__(self, redis: Redis, *, ttl_seconds: int, finished_ttl_seconds: int) -> None:
        self._redis = redis
        self._ttl = ttl_seconds
        self._finished_ttl = finished_ttl_seconds

    async def publish(
        self, turn_id: uuid.UUID, attempt: int, type_: EventType, **data: Any
    ) -> None:
        """Appends an event. A Redis failure is logged, not raised: the turn carries on
        and readers fall back to Postgres."""
        payload = json.dumps({"turn_id": str(turn_id), "attempt": attempt, **data})
        key = stream_key(turn_id)
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.xadd(
                    key, {"type": type_, "data": payload}, maxlen=MAX_EVENTS, approximate=True
                )
                pipe.expire(key, self._finished_ttl if type_ in TERMINAL else self._ttl)
                await pipe.execute()
        except RedisError:
            logger.warning("could not buffer a %s event of turn %s", type_, turn_id)

    async def publish_thread(
        self, thread_id: uuid.UUID, type_: ThreadEventType, **data: Any
    ) -> None:
        """Announces something that happened in the thread. Failures are logged only."""
        payload = json.dumps({"thread_id": str(thread_id), **data})
        key = thread_key(thread_id)
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.xadd(
                    key,
                    {"type": type_, "data": payload},
                    maxlen=MAX_THREAD_EVENTS,
                    approximate=True,
                )
                pipe.expire(key, self._ttl)
                await pipe.execute()
        except RedisError:
            logger.warning("could not buffer a %s event of thread %s", type_, thread_id)

    async def latest_thread_id(self, thread_id: uuid.UUID) -> str:
        entries = cast(list[_Entry], await self._redis.xrevrange(thread_key(thread_id), count=1))
        return entries[0][0].decode() if entries else "0-0"

    async def wait_thread(
        self, thread_id: uuid.UUID, last_id: str, block_ms: int
    ) -> list[TurnEvent]:
        result = cast(
            list[tuple[bytes, list[_Entry]]],
            await self._redis.xread({thread_key(thread_id): last_id}, block=block_ms),
        )
        return [_event(entry) for _, entries in result or [] for entry in entries]

    # The client returns bytes (no decode_responses); redis-py's stubs type stream
    # replies loosely, so they are cast to the shape Redis sends.
    async def first(self, turn_id: uuid.UUID) -> TurnEvent | None:
        entries = cast(list[_Entry], await self._redis.xrange(stream_key(turn_id), count=1))
        return _event(entries[0]) if entries else None

    async def after(self, turn_id: uuid.UUID, last_id: str) -> list[TurnEvent]:
        entries = cast(
            list[_Entry], await self._redis.xrange(stream_key(turn_id), min=f"({last_id}")
        )
        return [_event(entry) for entry in entries]

    async def wait(self, turn_id: uuid.UUID, last_id: str, block_ms: int) -> list[TurnEvent]:
        result = cast(
            list[tuple[bytes, list[_Entry]]],
            await self._redis.xread({stream_key(turn_id): last_id}, block=block_ms),
        )
        return [_event(entry) for _, entries in result or [] for entry in entries]

    async def exists(self, turn_id: uuid.UUID) -> bool:
        return bool(await self._redis.exists(stream_key(turn_id)))


_Entry = tuple[bytes, dict[bytes, bytes]]


def _event(entry: _Entry) -> TurnEvent:
    entry_id, fields = entry
    return TurnEvent(
        id=entry_id.decode(),
        type=fields[b"type"].decode(),
        data=json.loads(fields[b"data"]),
    )


@dataclass(frozen=True)
class ReaderTimings:
    # How long one blocking read waits; a ping goes out after each empty wait, so
    # proxies and the browser keep the connection open.
    ping_seconds: float = 15.0
    # How often the fallback checks Postgres for the end of the turn.
    poll_seconds: float = 1.0


DEFAULT_TIMINGS = ReaderTimings()


async def follow(
    buffer: TurnEventBuffer,
    sessions: async_sessionmaker[AsyncSession],
    turn_id: uuid.UUID,
    last_event_id: str | None,
    timings: ReaderTimings = DEFAULT_TIMINGS,
    on_idle: Callable[[], Awaitable[object]] | None = None,
) -> AsyncIterator[bytes]:
    """The turn's events after `last_event_id` (all of them if None), until it ends.

    Callers have already checked that the principal may see the turn. `on_idle` runs
    whenever a wait brings no event: the API takes the turn over there if its
    process died (runner.py), so a client that reconnected before the dead process's
    lease ran out is not left waiting for events that will never come.
    """
    position = last_event_id or "0-0"
    # Events of an attempt older than the newest one seen come from a process that
    # lost the turn and has not noticed yet; they are dropped.
    attempt = 0
    try:
        first = await buffer.first(turn_id)
        if first is None or first.type not in STARTS:
            # A buffer that expired (an old turn) or was lost (Redis restarted). Both
            # degrade resuming to the stored reply, so both are counted.
            record_degraded("stream_postgres_fallback")
            async for chunk in _from_postgres(sessions, turn_id, timings, on_idle):
                yield chunk
            return
        pending = await buffer.after(turn_id, position)
        while True:
            for event in pending:
                position = event.id
                event_attempt = int(event.data.get("attempt", 0))
                if event_attempt < attempt:
                    continue
                attempt = event_attempt
                yield event.encode()
                if event.type in TERMINAL:
                    return
            pending = await buffer.wait(turn_id, position, int(timings.ping_seconds * 1000))
            if not pending:
                if not await buffer.exists(turn_id):
                    break
                yield PING
                if on_idle is not None:
                    await on_idle()
    except RedisError:
        logger.warning("turn %s: event buffer unavailable, reading Postgres", turn_id)
        record_degraded("stream_postgres_fallback")
    # The buffer disappeared or failed while reading.
    async for chunk in _from_postgres(sessions, turn_id, timings, on_idle):
        yield chunk


async def _from_postgres(
    sessions: async_sessionmaker[AsyncSession],
    turn_id: uuid.UUID,
    timings: ReaderTimings,
    on_idle: Callable[[], Awaitable[object]] | None,
) -> AsyncIterator[bytes]:
    waited = 0.0
    while True:
        async with sessions() as db:
            turn = await db.get(AgentTurn, turn_id)
            if turn is None:
                yield _error(turn_id, "turn_not_found", "This turn no longer exists.")
                return
            if turn.status != TurnStatus.RUNNING:
                ids = [i for i in (turn.resumed_message_id, turn.assistant_message_id) if i]
                replies = list(
                    await db.scalars(
                        select(Message)
                        .where(Message.id.in_(ids))
                        .order_by(Message.created_at, Message.id)
                    )
                )
                yield TurnEvent(
                    FALLBACK_ID,
                    "turn.completed",
                    {
                        "turn_id": str(turn_id),
                        "attempt": 0,
                        "status": turn.status.value,
                        "replies": replies_payload(replies),
                    },
                ).encode()
                return
        await asyncio.sleep(timings.poll_seconds)
        if on_idle is not None:
            await on_idle()
        waited += timings.poll_seconds
        if waited >= timings.ping_seconds:
            waited = 0.0
            yield PING


def _error(turn_id: uuid.UUID, code: str, message: str) -> bytes:
    data = {"turn_id": str(turn_id), "attempt": 0, "code": code, "message": message}
    return TurnEvent("error", "error", data).encode()


async def follow_thread(
    buffer: TurnEventBuffer,
    thread_id: uuid.UUID,
    last_event_id: str | None,
    timings: ReaderTimings = DEFAULT_TIMINGS,
    on_idle: Callable[[], Awaitable[object]] | None = None,
) -> AsyncGenerator[bytes]:
    """The thread's announcements after `last_event_id` (from now on if None), until
    the client disconnects. Callers have checked that the principal may see the thread.
    `on_idle` runs after every quiet wait: the API starts an authorized request whose
    thread was busy, or takes over a turn whose process died."""
    try:
        position = last_event_id or await buffer.latest_thread_id(thread_id)
        yield PING
        while True:
            events = await buffer.wait_thread(thread_id, position, int(timings.ping_seconds * 1000))
            for event in events:
                position = event.id
                yield event.encode()
            if not events:
                yield PING
                if on_idle is not None:
                    await on_idle()
    except RedisError as exc:
        logger.warning("thread %s: event stream unavailable (%s)", thread_id, type(exc).__name__)
        record_degraded("thread_events_unavailable")
        data = {
            "thread_id": str(thread_id),
            "code": "events_unavailable",
            "message": "Live updates are unavailable. Reload to see new messages.",
        }
        yield TurnEvent("error", "error", data).encode()
