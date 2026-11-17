"""Turn leases: at most one process runs a turn at a time, and a dead one is replaced.

The process running a turn holds a lease on its `agent_turns` row and renews it while
it works. If the process dies, the lease runs out, and the next request about the turn
takes it over in one atomic UPDATE: of two requests trying at once, Postgres lets
exactly one change the row. The winner runs the turn again from its checkpoint as
attempt + 1 (runner.py).

Every statement compares with `now()`, the database clock, so processes on machines
with different clocks agree on when a lease has expired. Each one also checks the
attempt: a process whose attempt is not the row's current one has lost the turn,
and nothing it tries to write is accepted.
"""

import uuid
from datetime import timedelta

from sqlalchemy import func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import AgentTurn, TurnStatus


class LeaseLostError(Exception):
    """This process no longer holds the turn's lease; another attempt owns it."""


def expires(seconds: float) -> object:
    return func.now() + timedelta(seconds=seconds)


async def renew(
    db: AsyncSession, turn_id: uuid.UUID, owner: str, attempt: int, seconds: float
) -> bool:
    """Extends the lease. False if this process no longer holds it."""
    renewed = await db.scalar(
        update(AgentTurn)
        .where(
            AgentTurn.id == turn_id,
            AgentTurn.status == TurnStatus.RUNNING,
            AgentTurn.lease_owner == owner,
            AgentTurn.attempt == attempt,
        )
        .values(lease_expires_at=expires(seconds))
        .returning(AgentTurn.id)
    )
    await db.commit()
    return renewed is not None


async def finished_by(db: AsyncSession, turn_id: uuid.UUID, owner: str, attempt: int) -> bool:
    """True if this attempt itself finished the turn: a renewal then fails because the
    turn is no longer running, not because another process took it over."""
    finished = await db.scalar(
        select(AgentTurn.id).where(
            AgentTurn.id == turn_id,
            AgentTurn.status != TurnStatus.RUNNING,
            AgentTurn.lease_owner == owner,
            AgentTurn.attempt == attempt,
        )
    )
    return finished is not None


async def holds(db: AsyncSession, turn_id: uuid.UUID, owner: str, attempt: int) -> bool:
    """True if this process holds an unexpired lease on the turn right now."""
    held = await db.scalar(
        select(AgentTurn.id).where(
            AgentTurn.id == turn_id,
            AgentTurn.status == TurnStatus.RUNNING,
            AgentTurn.lease_owner == owner,
            AgentTurn.attempt == attempt,
            AgentTurn.lease_expires_at > func.now(),
        )
    )
    return held is not None


async def take_over(db: AsyncSession, turn_id: uuid.UUID, owner: str, seconds: float) -> int | None:
    """Takes over a running turn whose lease has expired. Returns the new attempt, or
    None if the turn is finished or its lease is still held."""
    attempt = await db.scalar(
        update(AgentTurn)
        .where(
            AgentTurn.id == turn_id,
            AgentTurn.status == TurnStatus.RUNNING,
            or_(AgentTurn.lease_expires_at.is_(None), AgentTurn.lease_expires_at < func.now()),
        )
        .values(
            lease_owner=owner,
            lease_expires_at=expires(seconds),
            attempt=AgentTurn.attempt + 1,
        )
        .returning(AgentTurn.attempt)
    )
    await db.commit()
    return attempt


async def release(db: AsyncSession, turn_id: uuid.UUID, owner: str, attempt: int) -> None:
    """Ends the lease now, so another process can take the turn over without waiting
    (graceful shutdown)."""
    await db.execute(
        update(AgentTurn)
        .where(
            AgentTurn.id == turn_id,
            AgentTurn.status == TurnStatus.RUNNING,
            AgentTurn.lease_owner == owner,
            AgentTurn.attempt == attempt,
        )
        .values(lease_expires_at=func.now())
    )
    await db.commit()
