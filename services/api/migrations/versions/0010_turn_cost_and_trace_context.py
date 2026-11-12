"""Cached input tokens and cost on replies; the trace context of each turn.

Revision ID: 0010
Revises: 0009
Created: 2026-11-12

Milestone D. Until now the cost of a reply could only be computed afterwards, and not
at all for cached input. The trace context (W3C `traceparent`) lets a takeover in
another process, or a background action turn, join the trace of the request that
created the turn. All columns are nullable: rows from before this revision have none.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0010"
down_revision: str | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("messages", sa.Column("cached_input_tokens", sa.Integer(), nullable=True))
    op.add_column("messages", sa.Column("cost_usd", sa.Numeric(12, 6), nullable=True))
    op.create_check_constraint(
        op.f("ck_messages_cost_fields_only_on_assistant"),
        "messages",
        "role = 'assistant' OR (cached_input_tokens IS NULL AND cost_usd IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_messages_cost_not_negative"),
        "messages",
        "cached_input_tokens >= 0 AND cost_usd >= 0",
    )
    op.add_column(
        "agent_turns",
        sa.Column("trace_context", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("agent_turns", "trace_context")
    op.drop_constraint(op.f("ck_messages_cost_not_negative"), "messages", type_="check")
    op.drop_constraint(op.f("ck_messages_cost_fields_only_on_assistant"), "messages", type_="check")
    op.drop_column("messages", "cost_usd")
    op.drop_column("messages", "cached_input_tokens")
