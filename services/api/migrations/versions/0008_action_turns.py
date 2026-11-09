"""Action turns: an agent turn may run an action request instead of answering a message.

Revision ID: 0008
Revises: 0007
Created: 2026-11-09

After a confirmation button or an operator's approval, the authorized request runs in
a background turn of its thread, with the same lease, takeover and fencing as a
customer turn. Such a turn has no customer message. Existing turns are message turns.
The downgrade deletes action turns, which cannot exist before this revision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0008"
down_revision: str | None = "0007"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "agent_turns",
        sa.Column(
            "trigger",
            sa.Enum("message", "action", name="turntrigger", native_enum=False, length=32),
            server_default=sa.text("'message'"),
            nullable=False,
        ),
    )
    op.add_column("agent_turns", sa.Column("action_request_id", sa.Uuid(), nullable=True))
    op.alter_column("agent_turns", "user_message_id", existing_type=sa.UUID(), nullable=True)
    op.create_foreign_key(
        op.f("fk_agent_turns_action_request_id_action_requests"),
        "agent_turns",
        "action_requests",
        ["action_request_id"],
        ["id"],
        ondelete="CASCADE",
        use_alter=True,
    )
    op.create_check_constraint(
        op.f("ck_agent_turns_trigger_valid"), "agent_turns", "trigger IN ('message', 'action')"
    )
    op.create_check_constraint(
        op.f("ck_agent_turns_trigger_matches_source"),
        "agent_turns",
        "(trigger = 'message') = (user_message_id IS NOT NULL)"
        " AND (trigger = 'action') = (action_request_id IS NOT NULL)",
    )


def downgrade() -> None:
    op.execute("DELETE FROM agent_turns WHERE trigger = 'action'")
    op.drop_constraint(op.f("ck_agent_turns_trigger_matches_source"), "agent_turns", type_="check")
    op.drop_constraint(op.f("ck_agent_turns_trigger_valid"), "agent_turns", type_="check")
    op.drop_constraint(
        op.f("fk_agent_turns_action_request_id_action_requests"),
        "agent_turns",
        type_="foreignkey",
    )
    op.alter_column("agent_turns", "user_message_id", existing_type=sa.UUID(), nullable=False)
    op.drop_column("agent_turns", "action_request_id")
    op.drop_column("agent_turns", "trigger")
