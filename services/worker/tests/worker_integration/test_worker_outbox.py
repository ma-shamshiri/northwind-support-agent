"""The outbox, the relay and the consumer group against Postgres and Redis.

The guarantees: an event committed with its change is delivered; a redelivered event
acts once; an event whose consumer crashed is delivered to another; an event that keeps
failing goes to the dead-letter stream; an event Redis lost is published again.
"""

import asyncio
import uuid
from typing import cast

import pytest
from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api import outbox
from northwind_api.turn_events import TurnEventBuffer, thread_key
from northwind_observability.testing import Metrics
from northwind_worker.consumer import Consumer, Entries, Event, Handler
from northwind_worker.notifications import NotificationHandler
from northwind_worker.relay import Relay

pytestmark = pytest.mark.integration

Sessions = async_sessionmaker[AsyncSession]


async def _write_event(sessions: Sessions, thread_id: uuid.UUID) -> None:
    async with sessions() as db, db.begin():
        outbox.add(
            db,
            outbox.CUSTOMER_NOTIFICATION,
            {
                "action_request_id": str(uuid.uuid4()),
                "thread_id": str(thread_id),
                "status": "executed",
            },
        )


def _relay(sessions: Sessions, redis: Redis, prefix: str) -> Relay:
    return Relay(sessions, redis, prefix=prefix, republish_after_seconds=0)


def _consumer(
    sessions: Sessions,
    redis: Redis,
    prefix: str,
    handler: Handler,
    *,
    name: str = "worker-a",
    claim_idle_seconds: float = 60,
    max_deliveries: int = 5,
) -> Consumer:
    return Consumer(
        sessions,
        redis,
        stream=f"{prefix}:customer.notification",
        dead_letter_stream=f"{prefix}:dead",
        group="notifications",
        name=name,
        handler=handler,
        claim_idle_seconds=claim_idle_seconds,
        max_deliveries=max_deliveries,
    )


def _notifications(redis: Redis) -> NotificationHandler:
    return NotificationHandler(TurnEventBuffer(redis, ttl_seconds=60, finished_ttl_seconds=60))


def _deliveries(db_engine: Engine) -> int:
    with db_engine.connect() as db:
        return int(db.scalar(text("SELECT count(*) FROM notification_deliveries")) or 0)


async def test_an_event_is_published_delivered_and_announced_once(
    sessions: Sessions, redis: Redis, prefix: str, db_engine: Engine, metrics: Metrics
) -> None:
    thread_id = uuid.uuid4()
    await _write_event(sessions, thread_id)
    consumer = _consumer(sessions, redis, prefix, _notifications(redis))
    await consumer.ensure_group()
    before = metrics.value("worker.events", outcome="processed")

    assert await _relay(sessions, redis, prefix).publish_pending() == 1
    assert await consumer.poll(block_ms=100) == 1

    assert _deliveries(db_engine) == 1
    announced = cast(Entries, await redis.xrange(thread_key(thread_id)))
    assert [fields[b"type"] for _, fields in announced] == [b"messages.changed"]
    assert metrics.value("worker.events", outcome="processed") == before + 1
    with db_engine.connect() as db:
        row = db.execute(text("SELECT published_at, publish_count FROM outbox_events")).one()
    assert row.published_at is not None
    assert row.publish_count == 1
    await redis.delete(thread_key(thread_id))


async def test_an_event_published_twice_acts_once(
    sessions: Sessions, redis: Redis, prefix: str, db_engine: Engine, metrics: Metrics
) -> None:
    await _write_event(sessions, uuid.uuid4())
    relay = _relay(sessions, redis, prefix)
    consumer = _consumer(sessions, redis, prefix, _notifications(redis))
    await consumer.ensure_group()
    await relay.publish_pending()
    await consumer.poll(block_ms=100)
    before = metrics.value("worker.events", outcome="duplicate")

    # As after a crash between XADD and the commit, or a requeue: published again.
    assert await relay.requeue_unfinished() == 0  # processed: nothing to requeue
    with db_engine.begin() as db:
        db.execute(text("UPDATE outbox_events SET published_at = NULL"))
    await relay.publish_pending()
    await consumer.poll(block_ms=100)

    assert _deliveries(db_engine) == 1
    assert metrics.value("worker.events", outcome="duplicate") == before + 1


async def test_an_event_of_a_crashed_worker_is_delivered_by_another(
    sessions: Sessions, redis: Redis, prefix: str, db_engine: Engine
) -> None:
    async def crash(db: AsyncSession, event: Event) -> None:
        raise RuntimeError("the worker process died here")

    await _write_event(sessions, uuid.uuid4())
    first = _consumer(sessions, redis, prefix, crash, name="worker-a", claim_idle_seconds=0.1)
    await first.ensure_group()
    await _relay(sessions, redis, prefix).publish_pending()
    await first.poll(block_ms=100)  # takes the entry, never acknowledges it
    assert _deliveries(db_engine) == 0

    await asyncio.sleep(0.2)
    second = _consumer(
        sessions, redis, prefix, _notifications(redis), name="worker-b", claim_idle_seconds=0.1
    )
    assert await second.poll(block_ms=100) == 1

    assert _deliveries(db_engine) == 1
    pending = await redis.xpending(second.stream, second.group)
    assert pending["pending"] == 0


async def test_an_event_that_keeps_failing_goes_to_the_dead_letter_stream(
    sessions: Sessions, redis: Redis, prefix: str, db_engine: Engine, metrics: Metrics
) -> None:
    async def broken(db: AsyncSession, event: Event) -> None:
        raise ValueError("a bug in the handler")

    await _write_event(sessions, uuid.uuid4())
    consumer = _consumer(sessions, redis, prefix, broken, claim_idle_seconds=0.05, max_deliveries=2)
    await consumer.ensure_group()
    relay = _relay(sessions, redis, prefix)
    await relay.publish_pending()
    before = metrics.value("worker.events", outcome="dead")

    for _ in range(4):
        await consumer.poll(block_ms=50)
        await asyncio.sleep(0.06)

    dead = cast(Entries, await redis.xrange(f"{prefix}:dead"))
    assert len(dead) == 1
    assert dead[0][1][b"group"] == b"notifications"
    assert metrics.value("worker.events", outcome="dead") == before + 1
    # Marked processed: the relay does not keep republishing it.
    assert await relay.requeue_unfinished() == 0


async def test_an_event_redis_lost_is_published_again(
    sessions: Sessions, redis: Redis, prefix: str, db_engine: Engine
) -> None:
    await _write_event(sessions, uuid.uuid4())
    relay = _relay(sessions, redis, prefix)
    consumer = _consumer(sessions, redis, prefix, _notifications(redis))
    await consumer.ensure_group()
    await relay.publish_pending()
    # Redis restarts empty before any worker read the stream.
    await redis.delete(consumer.stream)
    await consumer.ensure_group()
    assert await consumer.poll(block_ms=50) == 0

    # The reconciler finds the published, unprocessed event in Postgres.
    assert await relay.requeue_unfinished() == 1
    assert await relay.publish_pending() == 1
    assert await consumer.poll(block_ms=100) == 1

    assert _deliveries(db_engine) == 1
    with db_engine.connect() as db:
        assert db.scalar(text("SELECT publish_count FROM outbox_events")) == 2


async def test_a_failed_publish_keeps_the_event(
    sessions: Sessions, db_engine: Engine, prefix: str
) -> None:
    """Redis is down when the relay runs: the event stays unpublished for next time."""
    await _write_event(sessions, uuid.uuid4())
    down = Redis.from_url("redis://127.0.0.1:1/0")
    try:
        with pytest.raises(RedisError):
            await _relay(sessions, down, prefix).publish_pending()
    finally:
        await down.aclose()

    with db_engine.connect() as db:
        published = db.scalar(text("SELECT published_at FROM outbox_events"))
    assert published is None
