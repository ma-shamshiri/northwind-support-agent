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
from collections.abc import Iterable
from datetime import datetime
from decimal import Decimal
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    Enum,
    ForeignKey,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    Numeric,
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


class ActionStatus(StrEnum):
    """The life of an action request (actions.py has the allowed transitions)."""

    PROPOSED = "proposed"  # waiting for the customer
    CONFIRMED = "confirmed"  # confirmed, no approval needed: to be executed
    PENDING_APPROVAL = "pending_approval"  # confirmed, waiting for an operator
    APPROVED = "approved"  # approved by an operator: to be executed
    REJECTED = "rejected"
    CANCELLED = "cancelled"  # declined by the customer, or replaced by a new proposal
    EXPIRED = "expired"
    EXECUTED = "executed"
    FAILED = "failed"  # executed and refused by the backoffice; nothing happened


class ActorType(StrEnum):
    CUSTOMER = "customer"
    OPERATOR = "operator"
    AGENT = "agent"
    SYSTEM = "system"  # expiry


class AuditEventType(StrEnum):
    PROPOSED = "proposed"
    CONFIRMED = "confirmed"
    DECLINED = "declined"
    SUPERSEDED = "superseded"
    APPROVAL_REQUESTED = "approval_requested"
    APPROVED = "approved"
    REJECTED = "rejected"
    EXPIRED = "expired"
    EXECUTED = "executed"
    FAILED = "failed"


# The writes that become action requests: everything with consequences for the
# customer. A handoff only records a request for a colleague and runs directly.
ACTIONS = (
    "book_appointment",
    "reschedule_appointment",
    "cancel_appointment",
    "issue_credit",
    "change_plan",
)


def _in(column: str, values: Iterable[str]) -> str:
    """A CHECK expression listing the allowed values (constant strings from code)."""
    listed = ", ".join(f"'{value}'" for value in values)
    return f"{column} IN ({listed})"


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
    # When retention removed this demo user's conversation content but kept the user,
    # because action requests and their audit trail refer to it (retention.py).
    content_removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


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


class VoiceGrant(Base):
    """The voice worker's credential for one call (milestone E, ADR 0009).

    Issued to the thread's owner's session when a call starts; valid only for that
    thread's voice routes, for at most VOICE_GRANT_TTL_SECONDS, and never beyond the
    session it came from. Only the SHA-256 hash of the token is stored.
    """

    __tablename__ = "voice_grants"
    __table_args__ = (
        CheckConstraint("octet_length(token_hash) = 32", name="token_hash_is_sha256"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, unique=True)
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("sessions.id", ondelete="CASCADE"), index=True
    )
    thread_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("threads.id", ondelete="CASCADE"), index=True
    )
    room: Mapped[str] = mapped_column(Text)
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
            " 'approval_pending', 'handoff', 'apology', 'confirmation_request')",
            name="kind_valid",
        ),
        CheckConstraint(
            "input_tokens >= 0 AND output_tokens >= 0 AND embedding_tokens >= 0",
            name="tokens_not_negative",
        ),
        CheckConstraint(
            "role = 'assistant' OR (cached_input_tokens IS NULL AND cost_usd IS NULL)",
            name="cost_fields_only_on_assistant",
        ),
        CheckConstraint("cached_input_tokens >= 0 AND cost_usd >= 0", name="cost_not_negative"),
        CheckConstraint("channel IN ('text', 'voice')", name="channel_valid"),
        # What the customer heard exists only for the agent's spoken replies.
        CheckConstraint(
            "(spoken_content IS NULL AND interrupted IS NULL)"
            " OR (role = 'assistant' AND channel = 'voice')",
            name="spoken_only_on_voice_replies",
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
    # The action request this message proposes or reports on (from milestone B), so
    # the chat can show its confirmation buttons and current status. use_alter: the
    # tables refer to each other (requests name the turn that proposed them).
    action_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("action_requests.id", ondelete="SET NULL", use_alter=True)
    )
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    embedding_tokens: Mapped[int | None] = mapped_column(Integer)
    # From milestone D: the part of input_tokens served from the provider's prompt
    # cache, and the expected cost in USD of the turn's model calls and embeddings.
    cached_input_tokens: Mapped[int | None] = mapped_column(Integer)
    cost_usd: Mapped[Decimal | None] = mapped_column(Numeric(12, 6))
    # From milestone E: how the message was exchanged. A customer message's channel
    # comes from the credential that posted it (a voice grant means voice), never from
    # the request; the agent's replies take their turn's channel.
    channel: Mapped[str] = mapped_column(Text, default="text", server_default="text")
    # For spoken replies, reported by the voice worker after playback: the part the
    # customer heard (a prefix of `content`) and whether they talked over the rest.
    # NULL until reported, which counts as not heard.
    spoken_content: Mapped[str | None] = mapped_column(Text)
    interrupted: Mapped[bool | None] = mapped_column(Boolean)


class TurnTrigger(StrEnum):
    MESSAGE = "message"  # a customer message: the agent answers it
    ACTION = "action"  # an authorized action request runs, outside any customer turn


class AgentTurn(Base):
    """One agent run for one customer message, or one action request run in the
    background after a confirmation button or an operator's approval (milestone B).
    The turn row is what makes a retried request return the stored reply instead of
    running again. A running turn has a lease: the process running it renews
    `lease_expires_at`; once that has passed, another process may take the turn over,
    as attempt + 1 (leases.py)."""

    __tablename__ = "agent_turns"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'completed', 'failed')", name="status_valid"),
        CheckConstraint("(status = 'running') = (finished_at IS NULL)", name="finished_when_done"),
        CheckConstraint("attempt >= 1", name="attempt_positive"),
        CheckConstraint("trigger IN ('message', 'action')", name="trigger_valid"),
        CheckConstraint(
            "(trigger = 'message') = (user_message_id IS NOT NULL)"
            " AND (trigger = 'action') = (action_request_id IS NOT NULL)",
            name="trigger_matches_source",
        ),
        # One running turn per thread, enforced by the database: two turns at once
        # would interleave in the same LangGraph thread, and an action running while
        # the customer's turn proposes or confirms would race with it.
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
    # The customer message the turn answers (trigger "message"); unique, so a retried
    # message finds its turn. NULL for action turns: NULLs never collide.
    user_message_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("messages.id", ondelete="CASCADE"), unique=True
    )
    trigger: Mapped[TurnTrigger] = mapped_column(
        _string_enum(TurnTrigger), server_default=text("'message'")
    )
    # The request an action turn runs (trigger "action").
    action_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("action_requests.id", ondelete="CASCADE", use_alter=True)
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
    # The trace context (W3C headers) current when the turn was created, so every
    # attempt, in whichever process, belongs to the same trace (milestone D).
    trace_context: Mapped[dict[str, str] | None] = mapped_column(JSONB)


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


class ActionRequest(Base):
    """A write the agent wants to make, waiting for the customer's confirmation and,
    when policy requires, an operator's approval (actions.py). The arguments are the
    validated tool arguments; the account is the thread owner's, never the model's."""

    __tablename__ = "action_requests"
    __table_args__ = (
        CheckConstraint(_in("status", [s.value for s in ActionStatus]), name="status_valid"),
        CheckConstraint(_in("action", ACTIONS), name="action_valid"),
        CheckConstraint("char_length(summary) BETWEEN 1 AND 500", name="summary_length"),
        CheckConstraint(
            "char_length(operator_summary) BETWEEN 1 AND 800", name="operator_summary_length"
        ),
        CheckConstraint("credit_cents IS NULL OR credit_cents > 0", name="credit_positive"),
        CheckConstraint(
            "(action = 'issue_credit') = (credit_cents IS NOT NULL)", name="credit_only_for_credits"
        ),
        CheckConstraint("char_length(decision_note) <= 500", name="decision_note_length"),
        # A resumed run proposes with the same tool call again: one request, not two.
        UniqueConstraint("thread_id", "tool_call_id"),
        # At most one request waits for the customer per thread: a new proposal
        # replaces the old one, so "yes" can never confirm the wrong request.
        Index(
            "uq_action_requests_one_proposed_per_thread",
            "thread_id",
            unique=True,
            postgresql_where=text("status = 'proposed'"),
        ),
        Index(None, "thread_id", "created_at"),
        # The approval queue and the split-credit sum.
        Index(None, "status", "created_at"),
        Index(None, "account_id", "status"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    thread_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("threads.id", ondelete="CASCADE"))
    # The backoffice account of the thread's owner, copied when the request is made.
    account_id: Mapped[uuid.UUID]
    action: Mapped[str] = mapped_column(Text)
    arguments: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Written by code from the arguments and backoffice data, never by the model.
    summary: Mapped[str] = mapped_column(Text)
    # The same, for operators: third person, with the customer's name (milestone C).
    # NULL on requests made before then; the console falls back to `summary`.
    operator_summary: Mapped[str | None] = mapped_column(Text)
    # The account holder's name from the backoffice, copied at proposal so the queue
    # needs no backoffice call per row.
    customer_name: Mapped[str | None] = mapped_column(Text)
    # Tool results the agent had read in the conversation when it proposed this,
    # copied by code from the checkpoint: [{"tool", "result"}]. The evidence an
    # operator checks the model's note against.
    evidence: Mapped[list[dict[str, str]] | None] = mapped_column(JSONB)
    # Credits only: the amount, so the split-credit sum needs no JSON parsing.
    credit_cents: Mapped[int | None] = mapped_column(Integer)
    # The model's tool call that proposed it (unique per thread).
    tool_call_id: Mapped[str] = mapped_column(Text)
    # A rule that needs an operator whatever else happens (amount, downgrade), from
    # agent_core.actions.describe; the split-credit rule is applied at confirmation.
    approval_rule: Mapped[str | None] = mapped_column(Text)
    # The policy decision made at confirmation: rule, threshold, combined total.
    policy: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    status: Mapped[ActionStatus] = mapped_column(_string_enum(ActionStatus))
    # The customer turn that proposed it; a confirmation must come from a later one.
    proposed_turn_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("agent_turns.id", ondelete="CASCADE")
    )
    # The customer turn that confirmed it by message; NULL for the button.
    confirmed_turn_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_turns.id", ondelete="SET NULL")
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    decision_note: Mapped[str | None] = mapped_column(Text)
    # What the backoffice returned when the action ran (or why it was refused).
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class AuditEvent(Base):
    """Append-only record of everything that happened to an action request. No route
    changes it, and a trigger (migration 0006) refuses UPDATE and DELETE outright."""

    __tablename__ = "audit_events"
    __table_args__ = (
        CheckConstraint(_in("actor_type", [a.value for a in ActorType]), name="actor_type_valid"),
        CheckConstraint(_in("event", [e.value for e in AuditEventType]), name="event_valid"),
        # People are named; the agent and the system are not.
        CheckConstraint(
            "(actor_type IN ('customer', 'operator')) = (actor_user_id IS NOT NULL)",
            name="actor_user_for_people",
        ),
        Index(None, "action_request_id", "id"),
    )

    # A sequence, not a UUID: the order of events is part of the record.
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    action_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("action_requests.id"))
    actor_type: Mapped[ActorType] = mapped_column(_string_enum(ActorType))
    actor_user_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    event: Mapped[AuditEventType] = mapped_column(_string_enum(AuditEventType))
    details: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class OutboxEvent(Base):
    """An event for the worker, written in the same transaction as the change it
    reports (the transactional outbox): if the change commits, the event exists; if it
    rolls back, so does the event. The worker publishes it to a Redis stream and
    consumers act on it at least once, so Redis can always be rebuilt from here
    (services/worker). No foreign keys: the event outlives what it refers to."""

    __tablename__ = "outbox_events"
    __table_args__ = (
        CheckConstraint("char_length(topic) BETWEEN 1 AND 100", name="topic_length"),
        # The relay's query: oldest unpublished first.
        Index(
            "ix_outbox_events_unpublished",
            "id",
            postgresql_where=text("published_at IS NULL"),
        ),
    )

    # A sequence: events of one topic are published in the order they were written.
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    topic: Mapped[str] = mapped_column(Text)
    # IDs and codes only, never message text: events are kept after their thread.
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # The trace context of the change, so the consumer's work joins the same trace.
    trace_context: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # More than 1 when the reconciler republished it (Redis lost it, or a consumer
    # never finished).
    publish_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class ProcessedEvent(Base):
    """An outbox event a consumer has handled, written in the same transaction as the
    consumer's effect. A redelivered event finds its row and is acknowledged without
    acting twice: this is what makes at-least-once delivery act exactly once."""

    __tablename__ = "processed_events"

    event_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    consumer: Mapped[str] = mapped_column(Text, primary_key=True)
    processed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )


class NotificationDelivery(Base):
    """A customer notification about an action request, as sent by the worker. The
    channel is simulated (no email or SMS provider): the row is the delivery."""

    __tablename__ = "notification_deliveries"
    __table_args__ = (
        CheckConstraint("channel IN ('email_simulated')", name="channel_valid"),
        # One delivery per event, whatever the number of deliveries of the event.
        UniqueConstraint("event_id"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    event_id: Mapped[int] = mapped_column(BigInteger)
    thread_id: Mapped[uuid.UUID]
    action_request_id: Mapped[uuid.UUID]
    # The request's new status (executed, rejected, ...): the notification's subject.
    status: Mapped[str] = mapped_column(Text)
    channel: Mapped[str] = mapped_column(Text, server_default=text("'email_simulated'"))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.clock_timestamp()
    )
