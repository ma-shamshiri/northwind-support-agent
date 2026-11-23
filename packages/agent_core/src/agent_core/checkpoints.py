"""The LangGraph Postgres checkpointer on its own connection pool (decision 26).

The checkpointer uses psycopg 3 directly, not SQLAlchemy, so it gets a pool of its
own with the settings the library requires: autocommit (its migrations include
`CREATE INDEX CONCURRENTLY`, which cannot run in a transaction) and dict rows.

Its tables live in a separate schema, `agent_checkpoints`, chosen through the pool's
`search_path`: the library creates them without a schema prefix. Alembic only manages
the `public` schema, so `alembic check` never sees them and never proposes dropping
them. They are created by `setup_checkpoints`, run as a deployment step after
`alembic upgrade head` (`uv run northwind-api setup-checkpoints`), not at app startup:
several replicas starting at once would race on the same DDL, and the app's role
should not need DDL rights.
"""

import psycopg
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool

SCHEMA = "agent_checkpoints"


def conninfo(database_url: str) -> str:
    """psycopg wants a plain postgresql:// URL; the services use SQLAlchemy's
    postgresql+psycopg:// form for the same database."""
    return database_url.replace("postgresql+psycopg://", "postgresql://", 1)


def open_pool(database_url: str, *, max_size: int = 10) -> AsyncConnectionPool:
    """A pool for the checkpointer; the caller opens it (`await pool.open()`) and
    closes it. Every connection searches only the checkpoint schema."""
    return AsyncConnectionPool(
        conninfo(database_url),
        # psycopg_pool's default minimum is 4; keep idle connections to one.
        min_size=1,
        max_size=max_size,
        open=False,
        # Test each connection before handing it out (one round trip), as the
        # SQLAlchemy engines do with pool_pre_ping: an idle connection closed by a
        # Postgres restart would otherwise fail the next turn. The worker's pool can
        # sit idle for hours between takeovers (docs/game-days/01-api-pod-loss.md).
        check=AsyncConnectionPool.check_connection,
        kwargs={
            "autocommit": True,
            "row_factory": dict_row,
            # No server-side prepared statements: safe behind a connection pooler.
            "prepare_threshold": 0,
            "options": f"-c search_path={SCHEMA}",
        },
    )


async def setup_checkpoints(database_url: str) -> None:
    """Creates the schema and the checkpoint tables, or migrates them. Safe to repeat."""
    async with await psycopg.AsyncConnection.connect(
        conninfo(database_url), autocommit=True
    ) as conn:
        await conn.execute(f"CREATE SCHEMA IF NOT EXISTS {SCHEMA}")
    pool = open_pool(database_url, max_size=1)
    await pool.open()
    try:
        # The pool is typed for tuple rows; dict_row is set in its connection kwargs.
        await AsyncPostgresSaver(pool).setup()  # type: ignore[arg-type]
    finally:
        await pool.close()
