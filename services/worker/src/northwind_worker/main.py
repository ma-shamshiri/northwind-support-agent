"""The worker process: relay, consumers, periodic jobs and the sampler, until stopped.

Run with `uv run northwind-worker run`. Several workers may run at once: the relay
takes rows with SKIP LOCKED, and the consumer group shares entries among them.
SIGTERM or SIGINT stops it after the current step; anything it had not acknowledged is
delivered again (to it or another worker) after the claim time.
"""

import asyncio
import logging
import os
import socket
from collections.abc import Awaitable, Callable

from opentelemetry.metrics import Observation
from sqlalchemy import func, select

from northwind_api.actions import WAITING
from northwind_api.main import resources
from northwind_api.models import ActionRequest, OutboxEvent
from northwind_api.state import AppState
from northwind_api.turn_events import TurnEventBuffer
from northwind_observability.logs import configure_logging
from northwind_observability.metrics import observe_worker
from northwind_observability.telemetry import configure_telemetry, instrument_libraries
from northwind_worker import __version__
from northwind_worker.config import WorkerSettings
from northwind_worker.consumer import Consumer
from northwind_worker.jobs import JOBS, Job, with_lock
from northwind_worker.notifications import NotificationHandler
from northwind_worker.relay import CONSUMERS, Relay, stream_name

logger = logging.getLogger(__name__)

# Thread announcements the worker publishes expire like the API's.
THREAD_EVENTS_TTL_SECONDS = 600
SAMPLE_SECONDS = 15.0
REQUEUE_SECONDS = 30.0


class Gauges:
    """Last sampled queue depths, read by the observable gauges."""

    def __init__(self) -> None:
        self.unpublished = 0
        self.oldest_age = 0.0
        self.pending: dict[str, int] = {}
        self.requests: dict[str, int] = {}


class Worker:
    def __init__(self, settings: WorkerSettings, state: AppState) -> None:
        self.settings = settings
        self.state = state
        sessions = self._sessions = state.session_factory
        redis = self._redis = state.redis
        prefix = settings.worker_stream_prefix
        self.relay = Relay(
            sessions,
            redis,
            prefix=prefix,
            republish_after_seconds=settings.worker_republish_after_seconds,
        )
        buffer = TurnEventBuffer(
            redis,
            ttl_seconds=settings.stream_buffer_ttl_seconds,
            finished_ttl_seconds=THREAD_EVENTS_TTL_SECONDS,
        )
        name = f"{socket.gethostname()}:{os.getpid()}"
        self.consumers = [
            Consumer(
                sessions,
                redis,
                stream=stream_name(prefix, "customer.notification"),
                dead_letter_stream=stream_name(prefix, "dead"),
                group=CONSUMERS["customer.notification"],
                name=name,
                handler=NotificationHandler(buffer),
                claim_idle_seconds=settings.worker_claim_idle_seconds,
                max_deliveries=settings.worker_max_deliveries,
            )
        ]
        self.gauges = Gauges()

    async def run(self, stop: asyncio.Event) -> None:
        for consumer in self.consumers:
            await consumer.ensure_group()
        loops = [
            self._every(self.settings.worker_relay_interval_seconds, self.relay.publish_pending),
            self._every(REQUEUE_SECONDS, self.relay.requeue_unfinished),
            self._every(SAMPLE_SECONDS, self.sample),
            *(self._consume(consumer) for consumer in self.consumers),
            *(self._every(job.interval_seconds, self._job(job)) for job in JOBS),
        ]
        tasks = [asyncio.create_task(loop) for loop in loops]
        logger.info("worker started")
        await stop.wait()
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        logger.info("worker stopped")

    async def _every(self, seconds: float, step: Callable[[], Awaitable[object]]) -> None:
        while True:
            try:
                await step()
            except Exception:
                # A failed step (database or Redis down) is retried next time; the
                # loop itself must not die.
                logger.exception("worker step %s failed", getattr(step, "__name__", step))
            await asyncio.sleep(seconds)

    def _job(self, job: Job) -> Callable[[], Awaitable[object]]:
        async def step() -> None:
            await with_lock(self._sessions, job.name, lambda: job.run(self.state))

        step.__name__ = job.name
        return step

    async def _consume(self, consumer: Consumer) -> None:
        while True:
            try:
                await consumer.poll()
            except Exception:
                logger.exception("consumer %s failed to read", consumer.group)
                await asyncio.sleep(1.0)

    async def sample(self) -> None:
        async with self._sessions() as db:
            count, oldest = (
                await db.execute(
                    select(
                        func.count(),
                        func.extract("epoch", func.now() - func.min(OutboxEvent.created_at)),
                    ).where(OutboxEvent.published_at.is_(None))
                )
            ).one()
            waiting = await db.execute(
                select(ActionRequest.status, func.count())
                .where(ActionRequest.status.in_(WAITING))
                .group_by(ActionRequest.status)
            )
            self.gauges.requests = {str(status): int(n) for status, n in waiting}
        self.gauges.unpublished = int(count)
        self.gauges.oldest_age = float(oldest or 0.0)
        for consumer in self.consumers:
            summary = await self._redis.xpending(consumer.stream, consumer.group)
            self.gauges.pending[consumer.group] = int(summary["pending"])


async def run(settings: WorkerSettings, stop: asyncio.Event) -> None:
    configure_logging("northwind-worker", settings.log_level, settings.log_format)
    configure_telemetry("northwind-worker", __version__, settings.otel_exporter_otlp_endpoint)
    instrument_libraries()
    # The API's resources, agent and turn runner included: the sweeper runs turns
    # exactly as the API does, under the same leases.
    async with resources(settings) as state:
        worker = Worker(settings, state)
        gauges = worker.gauges
        observe_worker(
            lambda _: [Observation(gauges.unpublished)],
            lambda _: [Observation(gauges.oldest_age)],
            lambda _: [Observation(n, {"group": g}) for g, n in gauges.pending.items()],
            lambda _: [Observation(n, {"status": s}) for s, n in gauges.requests.items()],
        )
        await worker.run(stop)
