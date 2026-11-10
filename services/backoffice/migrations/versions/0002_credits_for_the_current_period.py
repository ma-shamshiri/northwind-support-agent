"""Credits for the current billing period: credits.invoice_id may be NULL.

Revision ID: 0002
Revises: 0001
Created: 2026-11-10

Billing is in arrears, so the month in progress has no invoice yet, and a credit for an
outage this month had nothing to name. NULL now means the current period. The
downgrade fails if such credits exist, rather than deleting them.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0002"
down_revision: str | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column("credits", "invoice_id", existing_type=sa.Uuid(), nullable=True)


def downgrade() -> None:
    op.alter_column("credits", "invoice_id", existing_type=sa.Uuid(), nullable=False)
