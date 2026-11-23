"""The checkpoint pool survives a Postgres restart.

Game day 1 (docs/game-days/01-api-pod-loss.md) found a turn failing with AdminShutdown:
the worker's sweeper took it over with a pooled connection that Postgres had closed
when it restarted half an hour earlier, and the pool handed it out unchecked. Here the
pooled connection's server process is terminated, as a restart does, and the pool must
replace it instead of failing the next query.
"""

import psycopg
import pytest

from agent_core.checkpoints import conninfo, open_pool

pytestmark = pytest.mark.integration


async def test_pool_replaces_a_connection_the_server_closed(checkpoint_database_url: str) -> None:
    pool = open_pool(checkpoint_database_url, max_size=1)
    await pool.open()
    try:
        async with pool.connection() as conn:
            cur = await conn.execute("select pg_backend_pid() as pid")
            row = await cur.fetchone()
            assert row is not None
            pid = row["pid"]  # type: ignore[call-overload]

        async with await psycopg.AsyncConnection.connect(
            conninfo(checkpoint_database_url), autocommit=True
        ) as admin:
            await admin.execute("select pg_terminate_backend(%s)", (pid,))

        async with pool.connection() as conn:
            cur = await conn.execute("select pg_backend_pid() as pid")
            row = await cur.fetchone()
            assert row is not None
            assert row["pid"] != pid  # type: ignore[call-overload]
    finally:
        await pool.close()
