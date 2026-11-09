"""Action requests, the audit log, and links from messages to requests.

Revision ID: 0006
Revises: 0005
Created: 2026-11-09

The audit log is append-only in the database itself: a trigger refuses every UPDATE
and DELETE, whatever code runs them. Row triggers do not fire on TRUNCATE, which the
test suite uses to start each test empty.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_KINDS_OLD = (
    "kind IN ('answer', 'clarifying_question', 'no_information', 'action_result',"
    " 'approval_pending', 'handoff', 'apology')"
)
_KINDS_NEW = (
    "kind IN ('answer', 'clarifying_question', 'no_information', 'action_result',"
    " 'approval_pending', 'handoff', 'apology', 'confirmation_request')"
)
_APPEND_ONLY_FUNCTION = """
CREATE FUNCTION audit_events_append_only() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'audit_events is append-only' USING ERRCODE = 'insufficient_privilege';
END;
$$
"""


def upgrade() -> None:
    op.create_table(
        "action_requests",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("thread_id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.Text(), nullable=False),
        sa.Column("arguments", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("credit_cents", sa.Integer(), nullable=True),
        sa.Column("policy", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "status",
            sa.Enum(
                "proposed",
                "confirmed",
                "pending_approval",
                "approved",
                "rejected",
                "cancelled",
                "expired",
                "executed",
                "failed",
                name="actionstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("proposed_turn_id", sa.Uuid(), nullable=False),
        sa.Column("confirmed_turn_id", sa.Uuid(), nullable=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("decided_by", sa.Uuid(), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(action = 'issue_credit') = (credit_cents IS NOT NULL)",
            name=op.f("ck_action_requests_credit_only_for_credits"),
        ),
        sa.CheckConstraint(
            "action IN ('book_appointment', 'reschedule_appointment', 'cancel_appointment', "
            "'issue_credit', 'change_plan')",
            name=op.f("ck_action_requests_action_valid"),
        ),
        sa.CheckConstraint(
            "status IN ('proposed', 'confirmed', 'pending_approval', 'approved', 'rejected', "
            "'cancelled', 'expired', 'executed', 'failed')",
            name=op.f("ck_action_requests_status_valid"),
        ),
        sa.CheckConstraint(
            "char_length(decision_note) <= 500",
            name=op.f("ck_action_requests_decision_note_length"),
        ),
        sa.CheckConstraint(
            "char_length(summary) BETWEEN 1 AND 500", name=op.f("ck_action_requests_summary_length")
        ),
        sa.CheckConstraint(
            "credit_cents IS NULL OR credit_cents > 0",
            name=op.f("ck_action_requests_credit_positive"),
        ),
        sa.ForeignKeyConstraint(
            ["confirmed_turn_id"],
            ["agent_turns.id"],
            name=op.f("fk_action_requests_confirmed_turn_id_agent_turns"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["decided_by"], ["users.id"], name=op.f("fk_action_requests_decided_by_users")
        ),
        sa.ForeignKeyConstraint(
            ["proposed_turn_id"],
            ["agent_turns.id"],
            name=op.f("fk_action_requests_proposed_turn_id_agent_turns"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["threads.id"],
            name=op.f("fk_action_requests_thread_id_threads"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_action_requests")),
    )
    op.create_index(
        op.f("ix_action_requests_account_id_status"),
        "action_requests",
        ["account_id", "status"],
        unique=False,
    )
    op.create_index(
        op.f("ix_action_requests_status_created_at"),
        "action_requests",
        ["status", "created_at"],
        unique=False,
    )
    op.create_index(
        op.f("ix_action_requests_thread_id_created_at"),
        "action_requests",
        ["thread_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_action_requests_one_proposed_per_thread",
        "action_requests",
        ["thread_id"],
        unique=True,
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.create_table(
        "audit_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=True), nullable=False),
        sa.Column("action_request_id", sa.Uuid(), nullable=False),
        sa.Column(
            "actor_type",
            sa.Enum(
                "customer",
                "operator",
                "agent",
                "system",
                name="actortype",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("actor_user_id", sa.Uuid(), nullable=True),
        sa.Column(
            "event",
            sa.Enum(
                "proposed",
                "confirmed",
                "declined",
                "superseded",
                "approval_requested",
                "approved",
                "rejected",
                "expired",
                "executed",
                "failed",
                name="auditeventtype",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column(
            "details",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("clock_timestamp()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "(actor_type IN ('customer', 'operator')) = (actor_user_id IS NOT NULL)",
            name=op.f("ck_audit_events_actor_user_for_people"),
        ),
        sa.CheckConstraint(
            "actor_type IN ('customer', 'operator', 'agent', 'system')",
            name=op.f("ck_audit_events_actor_type_valid"),
        ),
        sa.CheckConstraint(
            "event IN ('proposed', 'confirmed', 'declined', 'superseded', "
            "'approval_requested', 'approved', 'rejected', 'expired', 'executed', 'failed')",
            name=op.f("ck_audit_events_event_valid"),
        ),
        sa.ForeignKeyConstraint(
            ["action_request_id"],
            ["action_requests.id"],
            name=op.f("fk_audit_events_action_request_id_action_requests"),
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"], ["users.id"], name=op.f("fk_audit_events_actor_user_id_users")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(
        op.f("ix_audit_events_action_request_id_id"),
        "audit_events",
        ["action_request_id", "id"],
        unique=False,
    )
    op.add_column("messages", sa.Column("action_request_id", sa.Uuid(), nullable=True))
    op.create_foreign_key(
        op.f("fk_messages_action_request_id_action_requests"),
        "messages",
        "action_requests",
        ["action_request_id"],
        ["id"],
        ondelete="SET NULL",
        use_alter=True,
    )
    op.drop_constraint(op.f("ck_messages_kind_valid"), "messages", type_="check")
    op.create_check_constraint(op.f("ck_messages_kind_valid"), "messages", _KINDS_NEW)
    op.execute(_APPEND_ONLY_FUNCTION)
    op.execute(
        "CREATE TRIGGER audit_events_append_only BEFORE UPDATE OR DELETE ON audit_events"
        " FOR EACH ROW EXECUTE FUNCTION audit_events_append_only()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER audit_events_append_only ON audit_events")
    op.execute("DROP FUNCTION audit_events_append_only()")
    # Confirmation requests did not exist before this revision.
    op.execute("UPDATE messages SET kind = 'answer' WHERE kind = 'confirmation_request'")
    op.drop_constraint(op.f("ck_messages_kind_valid"), "messages", type_="check")
    op.create_check_constraint(op.f("ck_messages_kind_valid"), "messages", _KINDS_OLD)
    op.drop_constraint(
        op.f("fk_messages_action_request_id_action_requests"), "messages", type_="foreignkey"
    )
    op.drop_column("messages", "action_request_id")
    op.drop_index(op.f("ix_audit_events_action_request_id_id"), table_name="audit_events")
    op.drop_table("audit_events")
    op.drop_index(
        "uq_action_requests_one_proposed_per_thread",
        table_name="action_requests",
        postgresql_where=sa.text("status = 'proposed'"),
    )
    op.drop_index(op.f("ix_action_requests_thread_id_created_at"), table_name="action_requests")
    op.drop_index(op.f("ix_action_requests_status_created_at"), table_name="action_requests")
    op.drop_index(op.f("ix_action_requests_account_id_status"), table_name="action_requests")
    op.drop_table("action_requests")
