from collections.abc import Callable

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, MetaData, create_engine, inspect, text
from sqlalchemy.engine import URL

from northwind_api.models import Base
from northwind_knowledge.models import Base as KnowledgeBase

pytestmark = pytest.mark.integration

MigrateFn = Callable[[URL, str], None]

# The knowledge tables are defined in northwind_knowledge but migrated by this chain.
APP_TABLES = {
    "users",
    "sessions",
    "threads",
    "messages",
    "agent_turns",
    "handoff_requests",
    "action_requests",
    "audit_events",
    "outbox_events",
    "processed_events",
    "notification_deliveries",
    "voice_grants",
    "kb_documents",
    "kb_chunks",
    "kb_embeddings",
}


def _all_models() -> MetaData:
    # compare_metadata takes one MetaData; env.py's list of two is merged here.
    combined = MetaData()
    for metadata in (Base.metadata, KnowledgeBase.metadata):
        for table in metadata.tables.values():
            table.to_metadata(combined)
    return combined


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _has_vector(engine: Engine) -> bool:
    with engine.connect() as conn:
        count = conn.scalar(text("SELECT count(*) FROM pg_extension WHERE extname = 'vector'"))
    return bool(count == 1)


def test_upgrade_downgrade_upgrade(empty_database_url: URL, run_migration: MigrateFn) -> None:
    engine = create_engine(empty_database_url)
    try:
        run_migration(empty_database_url, "head")
        assert _tables(engine) == APP_TABLES | {"alembic_version"}
        assert _has_vector(engine)

        run_migration(empty_database_url, "base")
        # Alembic keeps its (now empty) version table; everything else is gone.
        assert _tables(engine) == {"alembic_version"}
        assert not _has_vector(engine)

        run_migration(empty_database_url, "head")
        assert _tables(engine) == APP_TABLES | {"alembic_version"}
        assert _has_vector(engine)
    finally:
        engine.dispose()


def test_models_match_migrations(db_engine: Engine) -> None:
    # Autogenerate's comparison between the ORM models and the migrated schema: any
    # difference means a model changed without a migration, or the reverse.
    with db_engine.connect() as conn:
        differences = compare_metadata(MigrationContext.configure(conn), _all_models())
    assert differences == []
