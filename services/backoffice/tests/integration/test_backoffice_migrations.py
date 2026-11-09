from collections.abc import Callable

import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Engine, create_engine, inspect, text
from sqlalchemy.engine import URL

from northwind_backoffice.catalogue import PLAN_CATALOGUE, PlanSpec
from northwind_backoffice.models import Base

pytestmark = pytest.mark.integration

MigrateFn = Callable[[URL, str], None]

TABLES = {
    "plans",
    "service_areas",
    "accounts",
    "devices",
    "connection_events",
    "outages",
    "appointment_slots",
    "appointment_slot_seats",
    "appointments",
    "invoices",
    "invoice_lines",
    "credits",
    "plan_changes",
    "idempotency_keys",
}


def _tables(engine: Engine) -> set[str]:
    return set(inspect(engine).get_table_names())


def _plans(engine: Engine) -> set[PlanSpec]:
    with engine.connect() as conn:
        rows = conn.execute(
            text("SELECT id, name, download_mbps, upload_mbps, monthly_price_cents FROM plans")
        )
        return {PlanSpec(*row) for row in rows}


def test_upgrade_downgrade_upgrade(empty_database_url: URL, run_migration: MigrateFn) -> None:
    engine = create_engine(empty_database_url)
    # The seeded rows must equal the catalogue constant other code relies on.
    catalogue = set(PLAN_CATALOGUE)
    try:
        run_migration(empty_database_url, "head")
        assert _tables(engine) == TABLES | {"alembic_version"}
        assert _plans(engine) == catalogue

        run_migration(empty_database_url, "base")
        assert _tables(engine) == {"alembic_version"}

        run_migration(empty_database_url, "head")
        assert _tables(engine) == TABLES | {"alembic_version"}
        assert _plans(engine) == catalogue
    finally:
        engine.dispose()


def test_models_match_migrations(db_engine: Engine) -> None:
    with db_engine.connect() as conn:
        differences = compare_metadata(MigrationContext.configure(conn), Base.metadata)
    assert differences == []


def test_models_cover_every_migrated_table() -> None:
    assert set(Base.metadata.tables) == TABLES
