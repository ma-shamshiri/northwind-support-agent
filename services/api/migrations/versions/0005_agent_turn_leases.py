"""Turn leases: which process runs a turn, until when, and in which attempt.

Revision ID: 0005
Revises: 0004
Created: 2026-11-09

Running turns from before this revision have no lease; they count as expired, so the
next request about them takes them over (runner.py).
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0005"
down_revision: str | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("agent_turns", sa.Column("lease_owner", sa.Text(), nullable=True))
    op.add_column(
        "agent_turns", sa.Column("lease_expires_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column(
        "agent_turns",
        sa.Column("attempt", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_check_constraint(
        op.f("ck_agent_turns_attempt_positive"), "agent_turns", "attempt >= 1"
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_agent_turns_attempt_positive"), "agent_turns", type_="check")
    op.drop_column("agent_turns", "attempt")
    op.drop_column("agent_turns", "lease_expires_at")
    op.drop_column("agent_turns", "lease_owner")
