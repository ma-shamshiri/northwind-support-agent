"""Retention: what is deleted, when, and what is kept. Run by the worker's jobs.

Demo data is synthetic, but conversations are what a real customer would write, so
they are treated as personal data and not kept longer than needed.

- **Sessions:** deleted one day after they expire or are revoked. Expiry is enforced on
  every request anyway; the day keeps recent rows for debugging a failed login.
- **Demo users, 7 days after their last session expired:**
  - *Without action requests:* deleted entirely: the user, their threads, messages,
    turns and case summaries (database cascade), their agent checkpoints, their Redis
    event buffers and their backoffice sandbox.
  - *With action requests:* the audit trail is append-only and refers to the requests,
    so the user, the requests and the audit events stay. Everything else is removed:
    message text and citations, case summaries, thread titles, checkpoints, event
    buffers and the sandbox. `users.content_removed_at` records when.
- **Orphaned sandboxes:** a backoffice sandbox older than a day that no user refers to
  (a session creation that failed halfway, an evaluation run's) is deleted.
- **Outbox events and processed-event records:** deleted after 7 days; notification
  deliveries after 30.

What is kept for users with action requests: the request (its code-written summaries,
the validated tool arguments, the evidence copied from tool results, the customer's
name from the backoffice) and its audit events (actors, times, the approval rule, an
operator's decision note). Audit events hold no conversation text. A credit's
`arguments.note` is written by the model and can repeat what the customer said, so it
is replaced too (the author's decision, 2026-11-12); the backoffice's copy goes with
the sandbox.
"""

import logging
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import Text, delete, exists, func, literal, null, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import (
    ActionRequest,
    AgentTurn,
    HandoffRequest,
    LoginSession,
    Message,
    NotificationDelivery,
    OutboxEvent,
    ProcessedEvent,
    Role,
    Thread,
    User,
)
from northwind_api.state import AppState
from northwind_api.turn_events import stream_key, thread_key

logger = logging.getLogger(__name__)

SESSION_GRACE = timedelta(days=1)
DEMO_RETENTION = timedelta(days=7)
ORPHAN_AGE = timedelta(days=1)
EVENT_RETENTION = timedelta(days=7)
DELIVERY_RETENTION = timedelta(days=30)
REMOVED = "[Removed after the retention period.]"


async def delete_expired_sessions(db: AsyncSession) -> int:
    cutoff = func.now() - SESSION_GRACE
    result = await db.execute(
        delete(LoginSession).where(
            or_(LoginSession.expires_at < cutoff, LoginSession.revoked_at < cutoff)
        )
    )
    await db.commit()
    return int(getattr(result, "rowcount", 0) or 0)


@dataclass(frozen=True)
class DueUser:
    user_id: uuid.UUID
    account_id: uuid.UUID | None
    has_requests: bool


async def due_demo_users(db: AsyncSession, limit: int = 100) -> list[DueUser]:
    """Demo users past retention: no session that expired less than DEMO_RETENTION
    ago (or is still valid), and not already reduced to their audit trail."""
    cutoff = func.now() - DEMO_RETENTION
    recent_session = exists().where(
        LoginSession.user_id == User.id, LoginSession.expires_at >= cutoff
    )
    has_requests = (
        exists()
        .where(ActionRequest.thread_id == Thread.id, Thread.owner_id == User.id)
        .correlate(User)
    )
    rows = await db.execute(
        select(User.id, User.backoffice_account_id, has_requests.label("has_requests"))
        .where(
            User.role == Role.DEMO_CUSTOMER,
            User.content_removed_at.is_(None),
            User.created_at < cutoff,
            ~recent_session,
        )
        .order_by(User.created_at)
        .limit(limit)
    )
    return [DueUser(r.id, r.backoffice_account_id, bool(r.has_requests)) for r in rows]


async def apply(state: AppState, user: DueUser) -> str:
    """Applies retention to one user: "deleted" or "content_removed". Safe to repeat:
    a step that already happened (a deleted sandbox) is skipped the second time."""
    async with state.session_factory() as db:
        threads = list(await db.scalars(select(Thread.id).where(Thread.owner_id == user.user_id)))
        turns = list(await db.scalars(select(AgentTurn.id).where(AgentTurn.thread_id.in_(threads))))
    # Outside the database first: if one of these fails, the user is still due and the
    # next run repeats everything.
    if state.checkpointer is not None:
        for thread_id in threads:
            await state.checkpointer.adelete_thread(str(thread_id))
    await _delete_buffers(state.redis, threads, turns)
    if user.account_id is not None:
        await state.sandboxes.remove(user.account_id)
    async with state.session_factory() as db, db.begin():
        if not user.has_requests:
            await db.execute(delete(User).where(User.id == user.user_id))
            return "deleted"
        await db.execute(
            update(Message)
            .where(Message.thread_id.in_(threads))
            # null(): SQL NULL, where None would store the JSON value null.
            .values(content=REMOVED, citations=null())
        )
        await db.execute(
            update(HandoffRequest)
            .where(HandoffRequest.thread_id.in_(threads))
            .values(summary=REMOVED)
        )
        await db.execute(update(Thread).where(Thread.id.in_(threads)).values(title=None))
        # A credit's note is written by the model and can repeat the customer's words;
        # the rest of the arguments (amount, reason, invoice) is the record.
        await db.execute(
            update(ActionRequest)
            .where(ActionRequest.thread_id.in_(threads), ActionRequest.arguments.has_key("note"))
            # || on JSONB replaces the key and keeps every other argument.
            .values(
                arguments=ActionRequest.arguments.op("||")(
                    func.jsonb_build_object("note", literal(REMOVED, Text))
                )
            )
        )
        await db.execute(
            update(User)
            .where(User.id == user.user_id)
            .values(
                content_removed_at=func.now(), backoffice_account_id=None, sandbox_scenario=None
            )
        )
    return "content_removed"


async def _delete_buffers(redis: Redis, threads: list[uuid.UUID], turns: list[uuid.UUID]) -> None:
    keys = [thread_key(t) for t in threads] + [stream_key(t) for t in turns]
    if not keys:
        return
    try:
        await redis.delete(*keys)
    except RedisError:
        # They expire on their own within the buffer TTL; nothing is kept longer.
        logger.warning("could not delete %s event buffers; they expire by themselves", len(keys))


async def orphaned_sandboxes(state: AppState) -> list[uuid.UUID]:
    """Sandboxes older than ORPHAN_AGE that no user of this database refers to."""
    old = await state.sandboxes.created_before(datetime.now(UTC) - ORPHAN_AGE)
    if not old:
        return []
    async with state.session_factory() as db:
        referenced = set(
            await db.scalars(
                select(User.backoffice_account_id).where(User.backoffice_account_id.in_(old))
            )
        )
    return [account for account in old if account not in referenced]


async def purge_events(db: AsyncSession) -> int:
    """Old outbox events, processed-event records and deliveries; returns how many."""
    removed = 0
    for statement in (
        delete(OutboxEvent).where(
            OutboxEvent.published_at.is_not(None),
            OutboxEvent.created_at < func.now() - EVENT_RETENTION,
        ),
        delete(ProcessedEvent).where(ProcessedEvent.processed_at < func.now() - EVENT_RETENTION),
        delete(NotificationDelivery).where(
            NotificationDelivery.created_at < func.now() - DELIVERY_RETENTION
        ),
    ):
        result = await db.execute(statement)
        removed += int(getattr(result, "rowcount", 0) or 0)
    await db.commit()
    return removed
