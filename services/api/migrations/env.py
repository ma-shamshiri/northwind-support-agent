"""Alembic environment: how migrations connect to the database.

The URL comes from DATABASE_URL (environment or `.env`), or from
`config.attributes["database_url"]` when tests run migrations programmatically
against a test database.

The target metadata is a list: the API's own tables and the knowledge tables
(northwind_knowledge.models), which live in this database because the agent runs
in the API service. One database, one migration history; `alembic check` compares
both.

Migrations run synchronously through the same psycopg 3 driver the app uses
asynchronously; a migration is a short, one-off script, so the async template's
extra machinery buys nothing. Each run is one transaction: Postgres supports
transactional DDL, so a failing migration leaves the schema unchanged.
"""

import logging

from alembic import context
from sqlalchemy import create_engine, pool

from northwind_api.config import DatabaseSettings
from northwind_api.models import Base
from northwind_knowledge.models import Base as KnowledgeBase

config = context.config
target_metadata = [Base.metadata, KnowledgeBase.metadata]

# Without alembic.ini there is no logging configuration; this makes the CLI print
# which revisions it applies. It does nothing if logging is already configured.
logging.basicConfig(level=logging.INFO, format="%(levelname)-5s [%(name)s] %(message)s")


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if isinstance(url, str):
        return url
    return DatabaseSettings().database_url.get_secret_value()


def run_migrations_offline() -> None:
    """Prints the SQL instead of running it (`alembic upgrade head --sql`)."""
    context.configure(url=_database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    # NullPool: one connection for the run, closed afterwards.
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    try:
        with engine.connect() as connection:
            context.configure(connection=connection, target_metadata=target_metadata)
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
