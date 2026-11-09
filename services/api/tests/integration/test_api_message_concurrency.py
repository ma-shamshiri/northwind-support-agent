"""Two transactions racing to store the same message, with the race forced.

Connection A inserts the message and holds its transaction open. Connection B then
stores the same message through the application code and must wait on A's
uncommitted row. When A commits, B must return A's row instead of a second one.
"""

import asyncio
import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.config import Settings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.models import Role
from northwind_api.sessions import Principal
from northwind_api.threads import create_user_message

pytestmark = pytest.mark.integration

# Bounds every wait, so a regression fails within seconds with a clear error
# instead of hanging the test run.
LOCK_TIMEOUT = "3s"
STATEMENT_TIMEOUT = "5s"
WAIT_SECONDS = 5.0


async def _set_timeouts(session: AsyncSession) -> None:
    # Session-level settings: they also cover the rest of this transaction,
    # which is the one that will block.
    await session.execute(text(f"SET lock_timeout = '{LOCK_TIMEOUT}'"))
    await session.execute(text(f"SET statement_timeout = '{STATEMENT_TIMEOUT}'"))


async def _wait_until_a_backend_waits_on_a_lock(engine: Engine) -> None:
    query = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        with engine.connect() as conn:
            if conn.scalar(query):
                return
        await asyncio.sleep(0.02)  # lets connection B's request proceed meanwhile
    pytest.fail("connection B never waited on A's uncommitted insert")


@pytest.mark.usefixtures("clean_database")
async def test_second_insert_waits_and_returns_the_committed_original(
    settings: Settings, db_engine: Engine
) -> None:
    user_id, thread_id, client_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with db_engine.begin() as conn:
        conn.execute(
            text("INSERT INTO users (id, role) VALUES (:id, 'demo_customer')"), {"id": user_id}
        )
        conn.execute(
            text("INSERT INTO threads (id, owner_id) VALUES (:id, :owner)"),
            {"id": thread_id, "owner": user_id},
        )
    principal = Principal(
        user_id=user_id,
        role=Role.DEMO_CUSTOMER,
        email=None,
        session_id=uuid.uuid4(),
        session_expires_at=datetime.now(UTC),
        backoffice_account_id=None,
        scenario=None,
    )

    engine = create_engine(settings.database_url)
    factory = create_session_factory(engine)
    try:
        async with factory() as a, factory() as b:
            await _set_timeouts(a)
            await _set_timeouts(b)

            original_id = uuid.uuid4()
            await a.execute(
                text(
                    "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                    " VALUES (:id, :thread, 'user', 'same message', :client)"
                ),
                {"id": original_id, "thread": thread_id, "client": client_id},
            )
            # A has not committed. B's insert must now block on the unique index.
            racing = asyncio.create_task(
                create_user_message(
                    b,
                    principal,
                    thread_id,
                    client_id,
                    "same message",
                    lease_owner="test",
                    lease_seconds=15,
                )
            )
            await _wait_until_a_backend_waits_on_a_lock(db_engine)
            assert not racing.done()

            await a.commit()
            async with asyncio.timeout(WAIT_SECONDS):
                stored = await racing
    finally:
        await engine.dispose()

    assert stored is not None
    assert stored.created is False
    assert stored.message.id == original_id
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM messages")) == 1
