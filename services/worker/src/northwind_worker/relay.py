"""The outbox relay: publishes outbox rows to Redis Streams, and republishes lost ones.

**Publishing.** Unpublished rows are taken oldest first with `FOR UPDATE SKIP LOCKED`
(two workers never take the same row), each is added to its topic's stream, and only
then is the row marked published, in the same transaction. A crash after XADD and
before the commit publishes the row again next time: a duplicate, which consumers
recognise (processed_events). The reverse order would lose the event.

**Republishing.** A row published long ago that its consumer has not finished is
published again. This covers Redis losing its data (the plan's durability rule:
Postgres is the record, Redis Streams can be rebuilt from it) and a consumer that keeps
dying before it acknowledges.
"""

import json
import logging
from datetime import timedelta

from redis.asyncio import Redis
from sqlalchemy import and_, exists, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api.models import OutboxEvent, ProcessedEvent

logger = logging.getLogger(__name__)

# The consumer group that handles each topic (consumer.py); a topic without one is
# never republished.
CONSUMERS: dict[str, str] = {"customer.notification": "notifications"}
# Entries kept per stream; far more than are ever pending at once.
MAX_STREAM_LENGTH = 10_000


def stream_name(prefix: str, topic: str) -> str:
    return f"{prefix}:{topic}"


class Relay:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        redis: Redis,
        *,
        prefix: str,
        republish_after_seconds: float,
    ) -> None:
        self._sessions = sessions
        self._redis = redis
        self._prefix = prefix
        self._republish_after = timedelta(seconds=republish_after_seconds)

    async def publish_pending(self, limit: int = 100) -> int:
        """Publishes up to `limit` unpublished events; returns how many."""
        async with self._sessions() as db, db.begin():
            rows = list(
                await db.scalars(
                    select(OutboxEvent)
                    .where(OutboxEvent.published_at.is_(None))
                    .order_by(OutboxEvent.id)
                    .limit(limit)
                    .with_for_update(skip_locked=True)
                )
            )
            for row in rows:
                # Added first, marked second: see the module docstring.
                await self._redis.xadd(
                    stream_name(self._prefix, row.topic),
                    {
                        "event_id": str(row.id),
                        "topic": row.topic,
                        "payload": json.dumps(row.payload),
                        "trace_context": json.dumps(row.trace_context or {}),
                    },
                    maxlen=MAX_STREAM_LENGTH,
                    approximate=True,
                )
                row.published_at = func.now()
                row.publish_count = OutboxEvent.publish_count + 1
        if rows:
            logger.info("published %s outbox events", len(rows))
        return len(rows)

    async def requeue_unfinished(self) -> int:
        """Marks events published too long ago and not processed as unpublished, so
        the next `publish_pending` sends them again. Returns how many."""
        unfinished = [
            and_(
                OutboxEvent.topic == topic,
                ~exists().where(
                    ProcessedEvent.event_id == OutboxEvent.id,
                    ProcessedEvent.consumer == consumer,
                ),
            )
            for topic, consumer in CONSUMERS.items()
        ]
        async with self._sessions() as db, db.begin():
            requeued = list(
                await db.scalars(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.published_at < func.now() - self._republish_after,
                        or_(*unfinished),
                    )
                    .values(published_at=None)
                    .returning(OutboxEvent.id)
                )
            )
        if requeued:
            logger.warning("requeued %s outbox events that no consumer finished", len(requeued))
        return len(requeued)
