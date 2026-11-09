"""Agent turns, reply metadata on messages, and handoff requests.

Revision ID: 0004
Revises: 0003
Created: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "handoff_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("tool_call_id", sa.Text(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason IN ('customer_request', 'unresolved', 'policy', 'complaint')",
            name=op.f("ck_handoff_requests_reason_valid"),
        ),
        sa.CheckConstraint(
            "char_length(summary) BETWEEN 1 AND 1000",
            name=op.f("ck_handoff_requests_summary_length"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_handoff_requests_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_handoff_requests")),
        sa.UniqueConstraint(
            "thread_id", "tool_call_id", name=op.f("uq_handoff_requests_thread_id_tool_call_id")
        ),
    )
    op.create_table(
        "agent_turns",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("user_message_id", sa.Uuid(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "running", "completed", "failed", name="turnstatus", native_enum=False, length=32
            ),
            nullable=False,
        ),
        sa.Column("resumed_message_id", sa.Uuid(), nullable=True),
        sa.Column("assistant_message_id", sa.Uuid(), nullable=True),
        sa.Column("error_code", sa.Text(), nullable=True),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'running') = (finished_at IS NULL)",
            name=op.f("ck_agent_turns_finished_when_done"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'completed', 'failed')", name=op.f("ck_agent_turns_status_valid")
        ),
        sa.ForeignKeyConstraint(
            ["assistant_message_id"],
            ["messages.id"],
            name=op.f("fk_agent_turns_assistant_message_id_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["resumed_message_id"],
            ["messages.id"],
            name=op.f("fk_agent_turns_resumed_message_id_messages"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_agent_turns_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["user_message_id"],
            ["messages.id"],
            name=op.f("fk_agent_turns_user_message_id_messages"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_agent_turns")),
        sa.UniqueConstraint("user_message_id", name=op.f("uq_agent_turns_user_message_id")),
    )
    op.create_index(op.f("ix_agent_turns_thread_id"), "agent_turns", ["thread_id"], unique=False)
    op.create_index(
        "uq_agent_turns_one_running_per_thread",
        "agent_turns",
        ["thread_id"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.add_column("messages", sa.Column("kind", sa.Text(), nullable=True))
    op.add_column(
        "messages", sa.Column("citations", postgresql.JSONB(astext_type=sa.Text()), nullable=True)
    )
    op.add_column("messages", sa.Column("model", sa.Text(), nullable=True))
    op.add_column("messages", sa.Column("input_tokens", sa.Integer(), nullable=True))
    op.add_column("messages", sa.Column("output_tokens", sa.Integer(), nullable=True))
    op.add_column("messages", sa.Column("embedding_tokens", sa.Integer(), nullable=True))
    # Autogenerate does not detect CHECK constraints on an existing table. Existing
    # rows have NULL in every new column, so they satisfy all three.
    op.create_check_constraint(
        op.f("ck_messages_reply_fields_only_on_assistant"),
        "messages",
        "role = 'assistant' OR (kind IS NULL AND citations IS NULL AND model IS NULL"
        " AND input_tokens IS NULL AND output_tokens IS NULL"
        " AND embedding_tokens IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_messages_kind_valid"),
        "messages",
        "kind IN ('answer', 'clarifying_question', 'no_information', 'action_result',"
        " 'approval_pending', 'handoff', 'apology')",
    )
    op.create_check_constraint(
        op.f("ck_messages_tokens_not_negative"),
        "messages",
        "input_tokens >= 0 AND output_tokens >= 0 AND embedding_tokens >= 0",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_messages_tokens_not_negative"), "messages", type_="check")
    op.drop_constraint(op.f("ck_messages_kind_valid"), "messages", type_="check")
    op.drop_constraint(
        op.f("ck_messages_reply_fields_only_on_assistant"), "messages", type_="check"
    )
    op.drop_column("messages", "embedding_tokens")
    op.drop_column("messages", "output_tokens")
    op.drop_column("messages", "input_tokens")
    op.drop_column("messages", "model")
    op.drop_column("messages", "citations")
    op.drop_column("messages", "kind")
    op.drop_index(
        "uq_agent_turns_one_running_per_thread",
        table_name="agent_turns",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index(op.f("ix_agent_turns_thread_id"), table_name="agent_turns")
    op.drop_table("agent_turns")
    op.drop_table("handoff_requests")
