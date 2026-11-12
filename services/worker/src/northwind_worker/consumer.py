"""Stream consumers: Redis Streams consumer groups with at-least-once delivery.

A consumer group shares a stream's entries among consumers (one per worker process):
each entry goes to one of them and stays *pending* until acknowledged (XACK). An entry
whose consumer died stays pending; after WORKER_CLAIM_IDLE_SECONDS another consumer
claims it (XAUTOCLAIM) and delivers it again. Delivery is therefore at least once, and
sometimes twice.

Handlers act exactly once anyway: the handler's effect and a `processed_events` row
are written in one transaction, and a redelivered event that finds its row is only
acknowledged. An event that fails WORKER_MAX_DELIVERIES times goes to the dead-letter
stream (<prefix>:dead) for a person to look at, and is marked processed so it is not
republished; it is counted and alerted on (`worker.events`, outcome `dead`).
"""

import json
import logging
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, cast

from opentelemetry import trace
from opentelemetry.trace import SpanKind
from redis.asyncio import Redis
from redis.exceptions import ResponseError
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api.models import ProcessedEvent
from northwind_observability import metrics
from northwind_observability.telemetry import context_from

logger = logging.getLogger(__name__)
tracer = trace.get_tracer("northwind_worker")


@dataclass(frozen=True)
class Event:
    id: int
    topic: str
    payload: dict[str, Any]
    trace_context: dict[str, str]


# Stream entries as redis-py returns them (bytes, no decoding).
Entries = list[tuple[bytes, dict[bytes, bytes]]]

# Runs inside the transaction that records the event as processed.
Handler = Callable[[AsyncSession, Event], Awaitable[None]]


def _parse(fields: dict[bytes, bytes]) -> Event:
    return Event(
        id=int(fields[b"event_id"]),
        topic=fields[b"topic"].decode(),
        payload=json.loads(fields[b"payload"]),
        trace_context=json.loads(fields.get(b"trace_context", b"{}")),
    )


class Consumer:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        redis: Redis,
        *,
        stream: str,
        dead_letter_stream: str,
        group: str,
        name: str,
        handler: Handler,
        claim_idle_seconds: float,
        max_deliveries: int,
    ) -> None:
        self._sessions = sessions
        self._redis = redis
        self.stream = stream
        self._dead = dead_letter_stream
        self.group = group
        self.name = name
        self._handler = handler
        self._claim_idle_ms = int(claim_idle_seconds * 1000)
        self._max_deliveries = max_deliveries

    async def ensure_group(self) -> None:
        try:
            # From the start of the stream ("0"), so events published before the first
            # worker started are delivered too.
            await self._redis.xgroup_create(self.stream, self.group, id="0", mkstream=True)
        except ResponseError as exc:
            if "BUSYGROUP" not in str(exc):
                raise

    async def poll(self, block_ms: int = 5000) -> int:
        """Handles reclaimed entries, then waits up to `block_ms` for new ones.
        Returns how many entries it handled."""
        handled = 0
        claimed = cast(
            Entries,
            (
                await self._redis.xautoclaim(
                    self.stream, self.group, self.name, min_idle_time=self._claim_idle_ms, count=10
                )
            )[1],
        )
        for entry_id, fields in claimed:
            if fields:  # an entry trimmed from the stream comes back empty
                await self._handle(entry_id, fields)
                handled += 1
        response = cast(
            list[tuple[bytes, Entries]] | None,
            await self._redis.xreadgroup(
                self.group, self.name, {self.stream: ">"}, count=10, block=block_ms
            ),
        )
        for _, entries in response or []:
            for entry_id, fields in entries:
                await self._handle(entry_id, fields)
                handled += 1
        return handled

    async def _deliveries(self, entry_id: bytes) -> int:
        pending = await self._redis.xpending_range(
            self.stream, self.group, min=entry_id, max=entry_id, count=1
        )
        return int(pending[0]["times_delivered"]) if pending else 1

    async def _handle(self, entry_id: bytes, fields: dict[bytes, bytes]) -> None:
        event = _parse(fields)
        labels = {"topic": event.topic}
        if await self._deliveries(entry_id) > self._max_deliveries:
            await self._dead_letter(entry_id, fields, event)
            metrics.worker_events.add(1, labels | {"outcome": "dead"})
            return
        with tracer.start_as_current_span(
            f"process {event.topic}",
            context=context_from(event.trace_context),
            kind=SpanKind.CONSUMER,
            attributes={"messaging.message.id": str(event.id), "northwind.consumer": self.group},
        ):
            try:
                async with self._sessions() as db, db.begin():
                    first = await self._record(db, event.id)
                    if first:
                        await self._handler(db, event)
            except Exception:
                # Not acknowledged: delivered again after the claim time, until it
                # succeeds or reaches the dead-letter stream.
                logger.exception("event %s (%s) failed", event.id, event.topic)
                metrics.worker_events.add(1, labels | {"outcome": "failed"})
                return
        await self._redis.xack(self.stream, self.group, entry_id)
        metrics.worker_events.add(1, labels | {"outcome": "processed" if first else "duplicate"})

    async def _record(self, db: AsyncSession, event_id: int) -> bool:
        """True if this consumer had not processed the event before."""
        inserted = await db.scalar(
            insert(ProcessedEvent)
            .values(event_id=event_id, consumer=self.group)
            .on_conflict_do_nothing()
            .returning(ProcessedEvent.event_id)
        )
        return inserted is not None

    async def _dead_letter(self, entry_id: bytes, fields: dict[bytes, bytes], event: Event) -> None:
        logger.error("event %s (%s) moved to the dead-letter stream", event.id, event.topic)
        dead: dict[Any, Any] = {**fields, b"group": self.group.encode()}
        await self._redis.xadd(self._dead, dead)
        async with self._sessions() as db, db.begin():
            # Marked processed so the relay does not republish it; the dead-letter
            # stream keeps it for a person to look at.
            await self._record(db, event.id)
        await self._redis.xack(self.stream, self.group, entry_id)
