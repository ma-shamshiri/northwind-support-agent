"""Database tables, as SQLAlchemy ORM models.

The schema itself is created and changed only by Alembic migrations
(`services/api/migrations`). These models must match the migrations exactly; a test
compares them, so drift fails the build.

IDs are UUIDs generated in Python (`uuid4`), not by the database: the plan keeps the
schema compatible with Postgres 17, which has no built-in `uuidv7()`.
Timestamps default to the database clock (`now()`), which is the only clock used
for expiry checks.
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

# Deterministic constraint and index names, so migrations can refer to (and drop)
# constraints by name instead of relying on names Postgres generates.
NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class Role(StrEnum):
    DEMO_CUSTOMER = "demo_customer"
    OPERATOR = "operator"


class MessageRole(StrEnum):
    USER = "user"
    ASSISTANT = "assistant"


class TurnStatus(StrEnum):
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"


def _string_enum(enum: type[StrEnum]) -> Enum:
    # Stored as plain strings with an explicit CHECK constraint (declared on each
    # table), not as a Postgres ENUM type: adding a value to a native ENUM needs
    # special migration handling, while a CHECK constraint is simply replaced.
    return Enum(
        enum,
        native_enum=False,
        create_constraint=False,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


class User(Base):
    __tablename__ = "users"
    __table_args__ = (
        CheckConstraint("role IN ('demo_customer', 'operator')", name="role_valid"),
        # Emails are stored lowercased, so uniqueness is case-insensitive.
        CheckConstraint("email = lower(email)", name="email_lowercase"),
        # An operator always has login credentials; a demo customer never has any.
        CheckConstraint(
            "role <> 'operator' OR (email IS NOT NULL AND password_hash IS NOT NULL)",
            name="operator_has_credentials",
        ),
        CheckConstraint(
            "role <> 'demo_customer' OR (email IS NULL AND password_hash IS NULL)",
            name="demo_customer_has_no_credentials",
        ),
        # The backoffice sandbox behind a demo customer (from M5). Operators never
        # have one. Nullable because demo users created before M5 have none; their
        # agent turns are refused with a request to start a new demo session.
        CheckConstraint(
            "role <> 'operator' OR backoffice_account_id IS NULL",
            name="operator_has_no_sandbox",
        ),
        CheckConstraint(
            "(backoffice_account_id IS NULL) = (sandbox_scenario IS NULL)",
            name="sandbox_fields_together",
        ),
        CheckConstraint("char_length(sandbox_scenario) <= 64", name="sandbox_scenario_length"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    role: Mapped[Role] = mapped_column(_string_enum(Role))
    email: Mapped[str | None] = mapped_column(Text, unique=True)
    password_hash: Mapped[str | None] = mapped_column(Text)
    # The only source of the customer's identity for the agent's tools: read from
    # the authenticated session's user, never from a request body or model output.
    backoffice_account_id: Mapped[uuid.UUID | None] = mapped_column(unique=True)
    sandbox_scenario: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class LoginSession(Base):
    """A login session. Only the SHA-256 hash of the bearer token is stored."""

    __tablename__ = "sessions"
    __table_args__ = (
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_is_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    created_at: Mapped[datetime] = _created_at()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Thread(Base):
    __tablename__ = "threads"
    __table_args__ = (
        CheckConstraint("char_length(title) <= 200", name="title_length"),
        # Serves "a customer's threads, newest first": Postgres scans the index
        # backwards for DESC, so no descending index is needed.
        Index(None, "owner_id", "updated_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    title: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"
    __table_args__ = (
        CheckConstraint("role IN ('user', 'assistant')", name="role_valid"),
        CheckConstraint("content <> ''", name="content_not_empty"),
        # Customer messages carry the client's idempotency key; assistant messages
        # (from milestone 5) are created by the server and have none.
        CheckConstraint(
            "role <> 'user' OR client_message_id IS NOT NULL",
            name="user_message_has_client_id",
        ),
        # Makes a retried request find the original message instead of inserting a
        # duplicate. NULLs are distinct in Postgres, so assistant rows never collide.
        UniqueConstraint("thread_id", "client_message_id"),
        Index(None, "thread_id", "created_at", "id"),
        # Reply metadata exists only on the agent's messages (from M5).
        CheckConstraint(
            "role = 'assistant' OR (kind IS NULL AND citations IS NULL AND model IS NULL"
            " AND input_tokens IS NULL AND output_tokens IS NULL"
            " AND embedding_tokens IS NULL)",
            name="reply_fields_only_on_assistant",
        ),
        CheckConstraint(
            "kind IN ('answer', 'clarifying_question', 'no_information', 'action_result',"
            " 'approval_pending', 'handoff', 'apology')",
            name="kind_valid",
        ),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND embedding_tokens >= 0",
            name="tokens_not_negative",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    role: Mapped[MessageRole] = mapped_column(_string_enum(MessageRole))
    content: Mapped[str] = mapped_column(Text)
    client_message_id: Mapped[uuid.UUID | None]
    created_at: Mapped[datetime] = _created_at()
    # For the agent's messages: the reply kind ("apology" when the turn failed), the
    # knowledge sections cited, and the model and tokens behind it (cost, M9).
    kind: Mapped[str | None] = mapped_column(Text)
    citations: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB)
    model: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    embedding_tokens: Mapped[int | None] = mapped_column(Integer)


class AgentTurn(Base):
    """One agent run for one customer message: what makes a retried request return the
    stored reply instead of running the agent again. A running turn has a lease: the
    process running it renews `lease_expires_at`; once that has passed, another
    process may take the turn over, as attempt + 1 (leases.py)."""

    __tablename__ = "agent_turns"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="status_valid"),
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_when_done"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        # One running turn per thread, enforced by the database: two turns at once
        # would interleave in the same LangGraph thread.
        Index(
            "uq_agent_turns_one_running_per_thread",
            "thread_id",
            unique=True,
            postgresql_where=text("status = 'running'"),
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("threads.id", ondelete="CASCADE"), index=True
    )
    user_message_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    status: Mapped[TurnStatus] = mapped_column(_string_enum(TurnStatus))
    # The outcome of an earlier, interrupted run finished at the start of this turn,
    # shown to the customer before this turn's reply.
    resumed_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    assistant_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="SET NULL")
    )
    error_code: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = _created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Which process runs the turn and until when, by the database clock. NULL on turns
    # from before leases existed: treated as expired.
    lease_owner: Mapped[str | None] = mapped_column(Text)
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # 1 for the first run; each takeover adds one. Only the current attempt may store
    # the turn's outcome.
    attempt: Mapped[int] = mapped_column(Integer, server_default=text("1"))


class HandoffRequest(Base):
    """A request for a human colleague with the agent's case summary. No routing yet."""

    __tablename__ = "handoff_requests"
    __table_args__ = (
        CheckConstraint(
            "reason IN ('customer_request', 'unresolved', 'policy', 'complaint')",
            name="reason_valid",
        ),
        CheckConstraint("char_length(summary) BETWEEN 1 AND 1000", name="summary_length"),
        # The same tool call recorded twice (a resumed run) is one case.
        UniqueConstraint("thread_id", "tool_call_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    tool_call_id: Mapped[str] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
