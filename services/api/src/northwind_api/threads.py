"""Data access for threads and messages, with authorization built in.

Every function takes the requesting `Principal` and applies the visibility rule
in its query: a demo customer sees only their own threads, an operator sees all.
A thread the principal may not see is reported exactly like a missing one (None),
so callers cannot reveal that it exists.
"""

import uuid
from dataclasses import dataclass

from sqlalchemy import ColumnElement, func, select, true, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api import leases
from northwind_api.models import AgentTurn, Message, MessageRole, Role, Thread, TurnStatus
from northwind_api.sessions import Principal
from northwind_observability.telemetry import current_carrier


class IdempotencyConflictError(Exception):
    """The client reused a client_message_id with different content."""


class TurnInProgressError(Exception):
    """The thread already has a running agent turn; nothing was stored."""


def can_read_thread(principal: Principal, owner_id: uuid.UUID) -> bool:
    return principal.role == Role.OPERATOR or principal.user_id == owner_id


def _visible_to(principal: Principal) -> ColumnElement[bool]:
    # The SQL form of can_read_thread, so filtering happens in the query itself
    # and a forgotten check cannot leak rows.
    if principal.role == Role.OPERATOR:
        return true()
    return Thread.owner_id == principal.user_id


async def create_thread(db: AsyncSession, principal: Principal, title: str | None) -> Thread:
    thread = Thread(owner_id=principal.user_id, title=title)
    db.add(thread)
    await db.flush()
    await db.refresh(thread)  # loads created_at and updated_at from the database
    await db.commit()
    return thread


async def list_threads(db: AsyncSession, principal: Principal, limit: int) -> list[Thread]:
    result = await db.scalars(
        select(Thread)
        .where(_visible_to(principal))
        .order_by(Thread.updated_at.desc(), Thread.id.desc())
        .limit(limit)
    )
    return list(result)


async def get_thread(db: AsyncSession, principal: Principal, thread_id: uuid.UUID) -> Thread | None:
    result: Thread | None = await db.scalar(
        select(Thread).where(Thread.id == thread_id, _visible_to(principal))
    )
    return result


async def list_messages(
    db: AsyncSession, principal: Principal, thread_id: uuid.UUID, limit: int
) -> list[Message] | None:
    """Oldest first. None if the thread does not exist or is not visible."""
    if await get_thread(db, principal, thread_id) is None:
        return None
    result = await db.scalars(
        select(Message)
        .where(Message.thread_id == thread_id)
        .order_by(Message.created_at, Message.id)
        .limit(limit)
    )
    return list(result)


async def get_turn(
    db: AsyncSession, principal: Principal, thread_id: uuid.UUID, turn_id: uuid.UUID
) -> AgentTurn | None:
    """The turn if it belongs to this thread and the principal may see the thread.
    None otherwise, exactly as for a missing turn."""
    result: AgentTurn | None = await db.scalar(
        select(AgentTurn)
        .join(Thread, Thread.id == AgentTurn.thread_id)
        .where(AgentTurn.id == turn_id, AgentTurn.thread_id == thread_id, _visible_to(principal))
    )
    return result


async def running_turn_id(db: AsyncSession, thread_id: uuid.UUID) -> uuid.UUID | None:
    """The thread's running turn, if any. Callers have checked the thread's visibility."""
    result: uuid.UUID | None = await db.scalar(
        select(AgentTurn.id).where(
            AgentTurn.thread_id == thread_id, AgentTurn.status == TurnStatus.RUNNING
        )
    )
    return result


@dataclass(frozen=True)
class StoredMessage:
    message: Message
    created: bool  # False when this was a retry and the original was returned
    # The turn answering the message; None for a message stored before M5.
    turn_id: uuid.UUID | None


async def create_user_message(
    db: AsyncSession,
    principal: Principal,
    thread_id: uuid.UUID,
    client_message_id: uuid.UUID,
    content: str,
    *,
    lease_owner: str,
    lease_seconds: float,
) -> StoredMessage | None:
    """Stores a customer message exactly once per (thread, client_message_id), with
    the running agent turn that will answer it, in one transaction. The turn's lease
    starts held by `lease_owner`, so no other process can take a new turn over.

    Returns None if the thread is not visible. Raises IdempotencyConflictError if
    the client_message_id was already used in this thread with different content,
    and TurnInProgressError (storing nothing) if another turn of the thread is still
    running: the unique index on running turns per thread decides.

    How retries stay safe: the insert says ON CONFLICT DO NOTHING on the unique
    (thread_id, client_message_id) constraint. A retry inserts nothing, so the
    original row is read and returned instead. If two identical requests race,
    Postgres makes the second insert wait until the first transaction commits;
    it then sees the conflict, inserts nothing, and reads the committed original.
    """
    if await get_thread(db, principal, thread_id) is None:
        return None

    inserted: Message | None = await db.scalar(
        insert(Message)
        .values(
            id=uuid.uuid4(),
            thread_id=thread_id,
            role=MessageRole.USER,
            content=content,
            client_message_id=client_message_id,
            channel=principal.channel,
        )
        .on_conflict_do_nothing(index_elements=[Message.thread_id, Message.client_message_id])
        .returning(Message)
    )
    if inserted is not None:
        # Only a new message changes the thread; a retry leaves updated_at alone.
        await db.execute(update(Thread).where(Thread.id == thread_id).values(updated_at=func.now()))
        turn = AgentTurn(
            id=uuid.uuid4(),
            thread_id=thread_id,
            user_message_id=inserted.id,
            status=TurnStatus.RUNNING,
            lease_owner=lease_owner,
            lease_expires_at=leases.expires(lease_seconds),
            attempt=1,
            trace_context=current_carrier() or None,
        )
        db.add(turn)
        try:
            await db.commit()
        except IntegrityError as exc:
            await db.rollback()
            if "uq_agent_turns_one_running_per_thread" in str(exc.orig):
                raise TurnInProgressError from None
            raise
        return StoredMessage(message=inserted, created=True, turn_id=turn.id)

    # A new statement in READ COMMITTED sees rows committed by other transactions,
    # including a concurrent request that won the insert.
    existing = (
        await db.scalars(
            select(Message).where(
                Message.thread_id == thread_id,
                Message.client_message_id == client_message_id,
            )
        )
    ).one()
    turn_id = await db.scalar(select(AgentTurn.id).where(AgentTurn.user_message_id == existing.id))
    await db.commit()
    if existing.content != content:
        raise IdempotencyConflictError
    return StoredMessage(message=existing, created=False, turn_id=turn_id)
