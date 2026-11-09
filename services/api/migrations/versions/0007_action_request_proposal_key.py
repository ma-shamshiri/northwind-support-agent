"""Action requests remember the tool call that proposed them, and the static rule.

Revision ID: 0007
Revises: 0006
Created: 2026-11-09

The tool call ID makes a proposal idempotent: a run resumed after a crash proposes
with the same call again and gets the same request. Requests from before this
revision (development data only) get their own ID as the call ID.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0007"
down_revision: str | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("action_requests", sa.Column("tool_call_id", sa.Text(), nullable=True))
    op.execute("UPDATE action_requests SET tool_call_id = id::text")
    op.alter_column("action_requests", "tool_call_id", nullable=False)
    op.add_column("action_requests", sa.Column("approval_rule", sa.Text(), nullable=True))
    op.create_unique_constraint(
        op.f("uq_action_requests_thread_id_tool_call_id"),
        "action_requests",
        ["thread_id", "tool_call_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_action_requests_thread_id_tool_call_id"), "action_requests", type_="unique"
    )
    op.drop_column("action_requests", "approval_rule")
    op.drop_column("action_requests", "tool_call_id")
