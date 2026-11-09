"""Demo users: the backoffice sandbox account behind each demo customer.

Revision ID: 0003
Revises: 0002
Created: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0003"
down_revision: str | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Nullable: demo users created before this revision have no sandbox. Existing
    # rows therefore satisfy every constraint below without a backfill.
    op.add_column("users", sa.Column("backoffice_account_id", sa.Uuid(), nullable=True))
    op.add_column("users", sa.Column("sandbox_scenario", sa.Text(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_users_backoffice_account_id"), "users", ["backoffice_account_id"]
    )
    op.create_check_constraint(
        op.f("ck_users_operator_has_no_sandbox"),
        "users",
        "role <> 'operator' OR backoffice_account_id IS NULL",
    )
    op.create_check_constraint(
        op.f("ck_users_sandbox_fields_together"),
        "users",
        "(backoffice_account_id IS NULL) = (sandbox_scenario IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_users_sandbox_scenario_length"),
        "users",
        "char_length(sandbox_scenario) <= 64",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_users_sandbox_scenario_length"), "users", type_="check")
    op.drop_constraint(op.f("ck_users_sandbox_fields_together"), "users", type_="check")
    op.drop_constraint(op.f("ck_users_operator_has_no_sandbox"), "users", type_="check")
    op.drop_constraint(op.f("uq_users_backoffice_account_id"), "users", type_="unique")
    op.drop_column("users", "sandbox_scenario")
    op.drop_column("users", "backoffice_account_id")
