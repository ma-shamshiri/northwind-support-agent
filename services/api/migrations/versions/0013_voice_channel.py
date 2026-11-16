"""The voice channel: message channel, what was heard, and voice grants.

Revision ID: 0013
Revises: 0012
Created: 2026-11-16

Milestone E (ADR 0009): every message records whether it was typed or spoken; a spoken
reply records the part the customer heard and whether they talked over the rest; the
voice worker acts for one customer on one thread through a short-lived grant, stored
as the hash of its token like sessions.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0013"
down_revision: str | None = "0012"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "voice_grants",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("room", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32", name=op.f("ck_voice_grants_token_hash_is_sha256")
        ),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["sessions.id"],
            name=op.f("fk_voice_grants_session_id_sessions"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_voice_grants_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_voice_grants")),
        sa.UniqueConstraint("token_hash", name=op.f("uq_voice_grants_token_hash")),
    )
    op.create_index(
        op.f("ix_voice_grants_session_id"), "voice_grants", ["session_id"], unique=False
    )
    op.create_index(op.f("ix_voice_grants_thread_id"), "voice_grants", ["thread_id"], unique=False)
    op.add_column(
        "messages", sa.Column("channel", sa.Text(), server_default="text", nullable=False)
    )
    op.add_column("messages", sa.Column("spoken_content", sa.Text(), nullable=True))
    op.add_column("messages", sa.Column("interrupted", sa.Boolean(), nullable=True))
    op.create_check_constraint(
        "ck_messages_channel_valid", "messages", "channel IN ('text', 'voice')"
    )
    op.create_check_constraint(
        "ck_messages_spoken_only_on_voice_replies",
        "messages",
        "(spoken_content IS NULL AND interrupted IS NULL)"
        " OR (role = 'assistant' AND channel = 'voice')",
    )


def downgrade() -> None:
    op.drop_constraint("ck_messages_spoken_only_on_voice_replies", "messages", type_="check")
    op.drop_constraint("ck_messages_channel_valid", "messages", type_="check")
    op.drop_column("messages", "interrupted")
    op.drop_column("messages", "spoken_content")
    op.drop_column("messages", "channel")
    op.drop_index(op.f("ix_voice_grants_thread_id"), table_name="voice_grants")
    op.drop_index(op.f("ix_voice_grants_session_id"), table_name="voice_grants")
    op.drop_table("voice_grants")
