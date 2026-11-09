"""Operator-facing summary, customer name and evidence on action requests.

Revision ID: 0009
Revises: 0008
Created: 2026-11-09

Milestone C: operators saw the customer's wording ("your invoice") and no name, and
could not check the agent's note against what it had read. All three columns are
nullable: requests made before this revision have none, and the console falls back
to the customer summary.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0009"
down_revision: str | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("action_requests", sa.Column("operator_summary", sa.Text(), nullable=True))
    op.add_column("action_requests", sa.Column("customer_name", sa.Text(), nullable=True))
    op.add_column(
        "action_requests",
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.create_check_constraint(
        op.f("ck_action_requests_operator_summary_length"),
        "action_requests",
        "char_length(operator_summary) BETWEEN 1 AND 800",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_action_requests_operator_summary_length"), "action_requests", type_="check"
    )
    op.drop_column("action_requests", "evidence")
    op.drop_column("action_requests", "customer_name")
    op.drop_column("action_requests", "operator_summary")
