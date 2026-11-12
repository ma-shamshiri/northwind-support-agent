"""Periodic jobs: expiry, the turn sweeper and retention (northwind_api.retention).

Each job runs under a Postgres advisory lock, held for the job's transaction, so with
several workers each job runs in one of them at a time. A job that fails is logged
and runs again at its next interval.

- **expire_action_requests** (every minute): requests past their deadline expire, the
  customer is told in the thread, and an outbox event notifies them.
- **sweep_turns** (every 30 seconds): a turn whose process died, and that nobody asked
  about since, is taken over (ADR 0005 leases); an authorized action request on a
  thread nobody has open is started. Both used to wait for a request to concern them.
- **retention** (hourly): expired sessions, demo users past retention, orphaned
  sandboxes and old outbox records.
"""

import logging
import zlib
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api import actions, retention
from northwind_api.actions import READY
from northwind_api.models import ActionRequest, AgentTurn, TurnStatus
from northwind_api.sandboxes import BackofficeUnavailableError
from northwind_api.state import AppState
from northwind_observability import metrics

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Job:
    name: str
    interval_seconds: float
    run: Callable[[AppState], Awaitable[None]]


async def with_lock(
    sessions: async_sessionmaker[AsyncSession], name: str, job: Callable[[], Awaitable[None]]
) -> bool:
    """Runs `job` if no other worker runs `name` now. Returns whether it ran."""
    key = zlib.crc32(f"northwind-worker:{name}".encode())
    async with sessions() as db, db.begin():
        locked = await db.scalar(text("SELECT pg_try_advisory_xact_lock(:key)"), {"key": key})
        if not locked:
            return False
        await job()
        return True


def _count(job: str, kind: str, n: int) -> None:
    if n:
        metrics.cleanup_deleted.add(n, {"job": job, "kind": kind})


async def expire_action_requests(state: AppState) -> None:
    async with state.session_factory() as db:
        expired = await actions.expire_overdue(db)
        await db.commit()
    for request in expired:
        await state.turn_events.publish_thread(request.thread_id, "messages.changed")
    _count("expire_action_requests", "action_request", len(expired))


async def sweep_turns(state: AppState) -> None:
    runner = state.runner
    if runner is None:
        return  # no agent configured in this process: nothing can run a turn
    async with state.session_factory() as db:
        orphaned = list(
            await db.scalars(
                select(AgentTurn.id).where(
                    AgentTurn.status == TurnStatus.RUNNING,
                    (AgentTurn.lease_expires_at.is_(None))
                    | (AgentTurn.lease_expires_at < func.now()),
                )
            )
        )
        running = select(AgentTurn.thread_id).where(AgentTurn.status == TurnStatus.RUNNING)
        waiting = list(
            await db.scalars(
                select(ActionRequest.thread_id)
                .where(ActionRequest.status.in_(READY), ActionRequest.thread_id.not_in(running))
                .distinct()
            )
        )
    for turn_id in orphaned:
        if await runner.take_over_if_expired(turn_id):
            logger.info("swept turn %s: taken over", turn_id)
    for thread_id in waiting:
        if await runner.kick(thread_id) is not None:
            logger.info("swept thread %s: started its authorized request", thread_id)


async def apply_retention(state: AppState) -> None:
    async with state.session_factory() as db:
        _count("retention", "session", await retention.delete_expired_sessions(db))
    async with state.session_factory() as db:
        due = await retention.due_demo_users(db)
    for user in due:
        try:
            outcome = await retention.apply(state, user)
        except BackofficeUnavailableError:
            logger.warning("retention of user %s waits for the backoffice", user.user_id)
            continue
        _count("retention", f"demo_user_{outcome}", 1)
    try:
        orphans = await retention.orphaned_sandboxes(state)
        for account_id in orphans:
            await state.sandboxes.remove(account_id)
        _count("retention", "orphaned_sandbox", len(orphans))
    except BackofficeUnavailableError:
        logger.warning("orphaned sandboxes wait for the backoffice")
    async with state.session_factory() as db:
        _count("retention", "outbox_record", await retention.purge_events(db))


JOBS = (
    Job("expire_action_requests", 60.0, expire_action_requests),
    Job("sweep_turns", 30.0, sweep_turns),
    Job("retention", 3600.0, apply_retention),
)
