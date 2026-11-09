"""The action request state machine: transitions, races, expiry and the audit log."""

import asyncio
import itertools
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_api import actions, cli
from northwind_api.actions import TRANSITIONS, ActionConflictError
from northwind_api.config import Settings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.models import ActionStatus, ActorType, AuditEventType

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]

S = ActionStatus
ACCOUNT = uuid.UUID("00000000-0000-4000-8000-000000000001")


@dataclass(frozen=True)
class Seeded:
    user_id: uuid.UUID
    operator_id: uuid.UUID
    thread_id: uuid.UUID
    turn_id: uuid.UUID


@pytest.fixture
async def sessions(settings: Settings) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(settings.database_url)
    yield create_session_factory(engine)
    await engine.dispose()


@pytest.fixture
def seeded(db_engine: Engine) -> Seeded:
    """A customer, an operator, and a thread with one completed turn."""
    ids = Seeded(uuid.uuid4(), uuid.uuid4(), uuid.uuid4(), uuid.uuid4())
    message_id = uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users (id, role) VALUES (:id, 'demo_customer')"),
            {"id": ids.user_id},
        )
        conn.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', 'op@example.com', 'x')"
            ),
            {"id": ids.operator_id},
        )
        conn.execute(
            text("INSERT INTO threads (id, owner_id) VALUES (:id, :owner)"),
            {"id": ids.thread_id, "owner": ids.user_id},
        )
        conn.execute(
            text(
                "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                " VALUES (:id, :thread, 'user', 'Credit me', :client)"
            ),
            {"id": message_id, "thread": ids.thread_id, "client": uuid.uuid4()},
        )
        conn.execute(
            text(
                "INSERT INTO agent_turns (id, thread_id, user_message_id, status, finished_at)"
                " VALUES (:id, :thread, :message, 'completed', now())"
            ),
            {"id": ids.turn_id, "thread": ids.thread_id, "message": message_id},
        )
    return ids


async def _propose(
    db: AsyncSession, seeded: Seeded, *, credit_cents: int = 2500, ttl: int = 1800
) -> uuid.UUID:
    request = await actions.create(
        db,
        thread_id=seeded.thread_id,
        account_id=ACCOUNT,
        action="issue_credit",
        arguments={"amount_cents": credit_cents},
        summary=f"A ${credit_cents / 100:.2f} credit on your November invoice",
        credit_cents=credit_cents,
        proposed_turn_id=seeded.turn_id,
        ttl_seconds=ttl,
        tool_call_id=f"call_{uuid.uuid4().hex[:8]}",
    )
    await db.commit()
    return request.id


def _force_status(db_engine: Engine, request_id: uuid.UUID, status: ActionStatus) -> None:
    with db_engine.begin() as conn:
        conn.execute(
            text("UPDATE action_requests SET status = :status WHERE id = :id"),
            {"status": status.value, "id": request_id},
        )


def _events(db_engine: Engine, request_id: uuid.UUID) -> list[str]:
    with db_engine.connect() as conn:
        return list(
            conn.scalars(
                text("SELECT event FROM audit_events WHERE action_request_id = :id ORDER BY id"),
                {"id": request_id},
            )
        )


ALLOWED = sorted((a, b) for a, targets in TRANSITIONS.items() for b in targets)
FORBIDDEN = sorted(
    (a, b) for a, b in itertools.product(S, S) if b not in TRANSITIONS.get(a, frozenset())
)


def test_the_transition_table_matches_the_documented_life_of_a_request() -> None:
    terminal = {S.REJECTED, S.CANCELLED, S.EXPIRED, S.EXECUTED, S.FAILED}
    assert set(TRANSITIONS) == set(S) - terminal
    assert len(ALLOWED) == 11
    assert len(ALLOWED) + len(FORBIDDEN) == len(S) ** 2


@pytest.mark.parametrize(("source", "target"), ALLOWED)
async def test_every_allowed_transition_changes_the_row_and_writes_an_audit_row(
    sessions: async_sessionmaker[AsyncSession],
    seeded: Seeded,
    db_engine: Engine,
    source: ActionStatus,
    target: ActionStatus,
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    _force_status(db_engine, request_id, source)
    async with sessions() as db:
        changed = await actions.transition(
            db,
            request_id,
            expected=(source,),
            to=target,
            event=AuditEventType.CONFIRMED,
            actor=ActorType.AGENT,
        )
        await db.commit()
    assert changed.status == target
    assert _events(db_engine, request_id) == ["proposed", "confirmed"]


@pytest.mark.parametrize(("source", "target"), FORBIDDEN)
async def test_every_other_transition_is_refused_before_touching_the_row(
    sessions: async_sessionmaker[AsyncSession],
    seeded: Seeded,
    db_engine: Engine,
    source: ActionStatus,
    target: ActionStatus,
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    _force_status(db_engine, request_id, source)
    async with sessions() as db:
        with pytest.raises(ValueError, match="no transition"):
            await actions.transition(
                db,
                request_id,
                expected=(source,),
                to=target,
                event=AuditEventType.CONFIRMED,
                actor=ActorType.AGENT,
            )
    assert _events(db_engine, request_id) == ["proposed"]


async def test_a_transition_from_a_status_the_row_is_not_in_conflicts(
    sessions: async_sessionmaker[AsyncSession], seeded: Seeded, db_engine: Engine
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
        with pytest.raises(ActionConflictError):
            await actions.transition(
                db,
                request_id,
                expected=(S.PENDING_APPROVAL,),
                to=S.APPROVED,
                event=AuditEventType.APPROVED,
                actor=ActorType.OPERATOR,
                actor_user_id=seeded.operator_id,
            )
        await db.rollback()
    assert _events(db_engine, request_id) == ["proposed"]


async def test_of_two_simultaneous_decisions_exactly_one_wins(
    sessions: async_sessionmaker[AsyncSession], seeded: Seeded, db_engine: Engine
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    _force_status(db_engine, request_id, S.PENDING_APPROVAL)

    async def decide(target: ActionStatus, event: AuditEventType) -> ActionStatus:
        async with sessions() as db:
            changed = await actions.transition(
                db,
                request_id,
                expected=(S.PENDING_APPROVAL,),
                to=target,
                event=event,
                actor=ActorType.OPERATOR,
                actor_user_id=seeded.operator_id,
            )
            # Holds the row lock briefly, so the other UPDATE waits on it and then
            # re-checks the status condition against the committed row.
            await asyncio.sleep(0.2)
            await db.commit()
            return changed.status

    for _ in range(5):
        _force_status(db_engine, request_id, S.PENDING_APPROVAL)
        results = await asyncio.gather(
            decide(S.APPROVED, AuditEventType.APPROVED),
            decide(S.REJECTED, AuditEventType.REJECTED),
            decide(S.APPROVED, AuditEventType.APPROVED),
            return_exceptions=True,
        )
        winners = [r for r in results if isinstance(r, ActionStatus)]
        losers = [r for r in results if isinstance(r, ActionConflictError)]
        assert (len(winners), len(losers)) == (1, 2), results
    decisions = [e for e in _events(db_engine, request_id) if e in ("approved", "rejected")]
    assert len(decisions) == 5  # one per round, never two


async def test_a_new_proposal_supersedes_the_one_waiting_for_the_customer(
    sessions: async_sessionmaker[AsyncSession], seeded: Seeded, db_engine: Engine
) -> None:
    async with sessions() as db:
        first = await _propose(db, seeded, credit_cents=500)
        second = await _propose(db, seeded, credit_cents=700)
        assert (await actions.get(db, first)).status == S.CANCELLED  # type: ignore[union-attr]
        assert (await actions.get(db, second)).status == S.PROPOSED  # type: ignore[union-attr]
    assert _events(db_engine, first) == ["proposed", "superseded"]
    # The database itself refuses a second waiting proposal in the thread.
    with pytest.raises(IntegrityError, match="uq_action_requests_one_proposed_per_thread"):
        _force_status(db_engine, first, S.PROPOSED)


async def test_overdue_requests_expire_and_the_customer_is_told(
    sessions: async_sessionmaker[AsyncSession], seeded: Seeded, db_engine: Engine
) -> None:
    async with sessions() as db:
        waiting = await _propose(db, seeded)
    with db_engine.begin() as conn:
        conn.execute(
            text("UPDATE action_requests SET expires_at = now() - interval '1 second'"),
        )
    async with sessions() as db:
        expired = await actions.expire_overdue(db, thread_id=seeded.thread_id)
        await db.commit()
        again = await actions.expire_overdue(db)
        await db.commit()
    assert [r.id for r in expired] == [waiting]
    assert again == []
    assert _events(db_engine, waiting) == ["proposed", "expired"]
    with db_engine.connect() as conn:
        message = conn.execute(
            text(
                "SELECT kind, content FROM messages"
                " WHERE action_request_id = :id AND role = 'assistant'"
            ),
            {"id": waiting},
        ).one()
    assert message.kind == "action_result"
    assert "expired before it was confirmed, so nothing was changed" in message.content


@pytest.mark.parametrize("status", [S.CONFIRMED, S.APPROVED, S.EXECUTED, S.REJECTED])
async def test_requests_that_are_not_waiting_never_expire(
    sessions: async_sessionmaker[AsyncSession],
    seeded: Seeded,
    db_engine: Engine,
    status: ActionStatus,
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    _force_status(db_engine, request_id, status)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE action_requests SET expires_at = now() - interval '1 hour'"))
    async with sessions() as db:
        assert await actions.expire_overdue(db) == []


async def test_a_request_waiting_for_approval_expires_with_its_own_wording(
    sessions: async_sessionmaker[AsyncSession], seeded: Seeded, db_engine: Engine
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
        await actions.transition(
            db,
            request_id,
            expected=(S.PROPOSED,),
            to=S.PENDING_APPROVAL,
            event=AuditEventType.APPROVAL_REQUESTED,
            actor=ActorType.CUSTOMER,
            actor_user_id=seeded.user_id,
            policy={"rule": "credit_above_threshold"},
        )
        await db.commit()
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE action_requests SET expires_at = now() - interval '1 second'"))
    async with sessions() as db:
        [expired] = await actions.expire_overdue(db, request_id=request_id)
        assert "could not review this request in time" in actions.expiry_message(expired)


@pytest.mark.parametrize(
    "statement",
    ["UPDATE audit_events SET event = 'approved'", "DELETE FROM audit_events"],
)
async def test_the_audit_log_cannot_be_changed_or_deleted(
    sessions: async_sessionmaker[AsyncSession],
    seeded: Seeded,
    db_engine: Engine,
    statement: str,
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    with pytest.raises(DBAPIError, match="audit_events is append-only"), db_engine.begin() as conn:
        conn.execute(text(statement))
    assert _events(db_engine, request_id) == ["proposed"]


async def test_the_expire_command_expires_overdue_requests(
    sessions: async_sessionmaker[AsyncSession],
    seeded: Seeded,
    db_engine: Engine,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with sessions() as db:
        request_id = await _propose(db, seeded)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE action_requests SET expires_at = now() - interval '1 second'"))
    monkeypatch.setenv("DATABASE_URL", settings.database_url.get_secret_value())
    assert await asyncio.to_thread(cli.main, ["expire-action-requests"]) == 0
    assert _events(db_engine, request_id) == ["proposed", "expired"]
