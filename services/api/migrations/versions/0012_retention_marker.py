"""When retention removed a demo user's conversation content.

Revision ID: 0012
Revises: 0011
Created: 2026-11-12

Milestone D, retention (northwind_api.retention): a demo user with action requests
cannot be deleted, because the append-only audit trail refers to the requests. Their
messages, case summaries and checkpoints are removed instead, and this column records
when, so the job does not process them again.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012"
down_revision: str | None = "0011"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "users", sa.Column("content_removed_at", sa.DateTime(timezone=True), nullable=True)
    )


def downgrade() -> None:
    op.drop_column("users", "content_removed_at")
