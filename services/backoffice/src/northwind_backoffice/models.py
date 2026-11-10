"""Backoffice tables, as SQLAlchemy ORM models.

The schema is created and changed only by Alembic migrations
(`services/backoffice/migrations`); a test compares these models with the migrated
schema, so drift fails the build. Conventions match the API service: UUIDs generated
in Python, timestamps from the database clock, enums stored as strings with CHECK
constraints, deterministic constraint names.

Money is always an integer number of cents, never a float. Every row below an
account or a service area is deleted with it (ON DELETE CASCADE), so a sandbox can be
removed in one statement.

Several business invariants are enforced here rather than only in code, so a bug or
a race cannot break them:
- an appointment slot can never hold more booked appointments than it has seats;
- an account has at most one booked appointment;
- a credit can only attach to an invoice of the same account.
"""

import uuid
from datetime import date, datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    Enum,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    MetaData,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class AccountStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    CANCELLED = "cancelled"


class ConnectionEventKind(StrEnum):
    CONNECTED = "connected"
    DISCONNECTED = "disconnected"


class OutageStatus(StrEnum):
    INVESTIGATING = "investigating"
    IDENTIFIED = "identified"
    RESOLVED = "resolved"


class AppointmentStatus(StrEnum):
    BOOKED = "booked"
    CANCELLED = "cancelled"
    COMPLETED = "completed"


class InvoiceStatus(StrEnum):
    OPEN = "open"
    PAID = "paid"


class InvoiceLineKind(StrEnum):
    RECURRING = "recurring"
    ONE_OFF = "one_off"


class CreditReason(StrEnum):
    OUTAGE = "outage"
    SERVICE_ISSUE = "service_issue"
    BILLING_ERROR = "billing_error"
    GOODWILL = "goodwill"


def _string_enum(enum: type[StrEnum]) -> Enum:
    # Plain strings plus an explicit CHECK constraint on each table, not a native
    # Postgres ENUM: adding a value later is a simple constraint replacement.
    return Enum(
        enum,
        native_enum=False,
        create_constraint=False,
        length=32,
        values_callable=lambda members: [m.value for m in members],
    )


def _one_of(column: str, enum: type[StrEnum]) -> str:
    values = ", ".join(f"'{member.value}'" for member in enum)
    return f"{column} IN ({values})"


def _created_at() -> Mapped[datetime]:
    return mapped_column(DateTime(timezone=True), server_default=func.now())


def _account_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))


def _area_fk() -> Mapped[uuid.UUID]:
    return mapped_column(ForeignKey("service_areas.id", ondelete="CASCADE"))


class Plan(Base):
    """The fixed plan catalogue, seeded by migration 0001; never created by the API."""

    __tablename__ = "plans"
    __table_args__ = (
        CheckConstraint("download_mbps > 0 AND upload_mbps > 0", name="speeds_positive"),
        CheckConstraint("monthly_price_cents > 0", name="price_positive"),
    )

    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    download_mbps: Mapped[int] = mapped_column(Integer)
    upload_mbps: Mapped[int] = mapped_column(Integer)
    monthly_price_cents: Mapped[int] = mapped_column(Integer)


class ServiceArea(Base):
    """A neighbourhood served by one network segment. Each sandbox gets its own, so
    outages and appointment slots in one demo never affect another."""

    __tablename__ = "service_areas"

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    code: Mapped[str] = mapped_column(Text, unique=True)
    name: Mapped[str] = mapped_column(Text)
    # IANA name such as "America/Chicago"; "evening" and slot windows are local time.
    timezone: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Account(Base):
    __tablename__ = "accounts"
    __table_args__ = (
        CheckConstraint(_one_of("status", AccountStatus), name="status_valid"),
        CheckConstraint(
            "customer_name <> '' AND char_length(customer_name) <= 200", name="name_length"
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    customer_name: Mapped[str] = mapped_column(Text)
    service_area_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_areas.id", ondelete="CASCADE"), index=True
    )
    plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    status: Mapped[AccountStatus] = mapped_column(_string_enum(AccountStatus))
    # The sandbox scenario template this account was provisioned from.
    scenario: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class Device(Base):
    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("account_id", "serial_number"),)

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_fk()
    model: Mapped[str] = mapped_column(Text)
    serial_number: Mapped[str] = mapped_column(Text)
    installed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class ConnectionEvent(Base):
    __tablename__ = "connection_events"
    __table_args__ = (
        CheckConstraint(_one_of("kind", ConnectionEventKind), name="kind_valid"),
        # Serves "a device's events in a time range, oldest first".
        Index(None, "device_id", "occurred_at"),
    )

    # A sequence, not a UUID: events are numerous, never referenced from outside,
    # and the integer breaks ties between events with the same timestamp.
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    device_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("devices.id", ondelete="CASCADE"))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    kind: Mapped[ConnectionEventKind] = mapped_column(_string_enum(ConnectionEventKind))


class Outage(Base):
    __tablename__ = "outages"
    __table_args__ = (
        CheckConstraint(_one_of("status", OutageStatus), name="status_valid"),
        # Resolved exactly when it has an end time.
        CheckConstraint("(status = 'resolved') = (ended_at IS NOT NULL)", name="resolved_has_end"),
        CheckConstraint("ended_at > started_at", name="ends_after_start"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    service_area_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("service_areas.id", ondelete="CASCADE"), index=True
    )
    summary: Mapped[str] = mapped_column(Text)
    status: Mapped[OutageStatus] = mapped_column(_string_enum(OutageStatus))
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppointmentSlot(Base):
    """A technician visit window in one service area."""

    __tablename__ = "appointment_slots"
    __table_args__ = (
        CheckConstraint("ends_at > starts_at", name="ends_after_start"),
        UniqueConstraint("service_area_id", "starts_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    service_area_id: Mapped[uuid.UUID] = _area_fk()
    starts_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    ends_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AppointmentSlotSeat(Base):
    """One technician available in a slot. A slot's capacity is its number of seats.

    Capacity is modelled as rows instead of a counter so that the database itself
    rules out overbooking: every booked appointment occupies one seat (foreign key),
    and a seat holds at most one booked appointment (partial unique index on
    appointments). No code path, buggy or concurrent, can exceed capacity.
    """

    __tablename__ = "appointment_slot_seats"
    __table_args__ = (CheckConstraint("seat_no >= 1", name="seat_no_positive"),)

    slot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("appointment_slots.id", ondelete="CASCADE"), primary_key=True
    )
    seat_no: Mapped[int] = mapped_column(SmallInteger, primary_key=True)


_BOOKED = text("status = 'booked'")


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint(_one_of("status", AppointmentStatus), name="status_valid"),
        CheckConstraint("char_length(reason) <= 500", name="reason_length"),
        ForeignKeyConstraint(
            ["slot_id", "seat_no"],
            ["appointment_slot_seats.slot_id", "appointment_slot_seats.seat_no"],
            ondelete="CASCADE",
        ),
        # A seat holds at most one booked appointment: the capacity guarantee.
        Index(
            "uq_appointments_booked_seat",
            "slot_id",
            "seat_no",
            unique=True,
            postgresql_where=_BOOKED,
        ),
        # An account has at most one booked appointment at a time.
        Index(
            "uq_appointments_booked_account",
            "account_id",
            unique=True,
            postgresql_where=_BOOKED,
        ),
        Index(None, "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_fk()
    slot_id: Mapped[uuid.UUID]
    seat_no: Mapped[int] = mapped_column(SmallInteger)
    status: Mapped[AppointmentStatus] = mapped_column(_string_enum(AppointmentStatus))
    reason: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Invoice(Base):
    __tablename__ = "invoices"
    __table_args__ = (
        CheckConstraint(_one_of("status", InvoiceStatus), name="status_valid"),
        CheckConstraint("period_end > period_start", name="period_valid"),
        CheckConstraint("due_on >= issued_on", name="due_after_issue"),
        UniqueConstraint("account_id", "period_start"),
        # Target of the credits foreign key that pins a credit to its own account.
        UniqueConstraint("id", "account_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_fk()
    # Half-open billing period [period_start, period_end).
    period_start: Mapped[date] = mapped_column(Date)
    period_end: Mapped[date] = mapped_column(Date)
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date] = mapped_column(Date)
    status: Mapped[InvoiceStatus] = mapped_column(_string_enum(InvoiceStatus))


class InvoiceLine(Base):
    """An invoice's total is the sum of its lines; it is not stored, so it cannot drift."""

    __tablename__ = "invoice_lines"
    __table_args__ = (
        CheckConstraint(_one_of("kind", InvoiceLineKind), name="kind_valid"),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    invoice_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("invoices.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[InvoiceLineKind] = mapped_column(_string_enum(InvoiceLineKind))
    description: Mapped[str] = mapped_column(Text)
    amount_cents: Mapped[int] = mapped_column(Integer)


class Credit(Base):
    __tablename__ = "credits"
    __table_args__ = (
        CheckConstraint(_one_of("reason_code", CreditReason), name="reason_code_valid"),
        CheckConstraint("amount_cents > 0", name="amount_positive"),
        CheckConstraint("char_length(note) <= 500", name="note_length"),
        # (invoice, account) must exist together: a credit cannot attach to another
        # account's invoice, whatever the caller sends.
        ForeignKeyConstraint(
            ["invoice_id", "account_id"],
            ["invoices.id", "invoices.account_id"],
            ondelete="CASCADE",
        ),
        # Serves the rolling 30-day credit total per account.
        Index(None, "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_fk()
    # The billing period the credit compensates: an issued invoice, or NULL for the
    # current period, which has no invoice yet (billing is in arrears). Either way the
    # credit appears on the next invoice issued. A NULL skips the foreign key check
    # (MATCH SIMPLE), and nothing else can be attached to another account's invoice.
    invoice_id: Mapped[uuid.UUID | None]
    amount_cents: Mapped[int] = mapped_column(Integer)
    reason_code: Mapped[CreditReason] = mapped_column(_string_enum(CreditReason))
    note: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = _created_at()


class PlanChange(Base):
    __tablename__ = "plan_changes"
    __table_args__ = (
        CheckConstraint("from_plan_id <> to_plan_id", name="plan_differs"),
        Index(None, "account_id", "created_at"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    account_id: Mapped[uuid.UUID] = _account_fk()
    from_plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    to_plan_id: Mapped[str] = mapped_column(ForeignKey("plans.id"))
    effective_on: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = _created_at()


class IdempotencyKey(Base):
    """A write request seen before, with the response it produced.

    The row is inserted (claimed) and its response filled in by the same transaction
    as the write's side effect, so a committed row always has a response; the
    response columns are NULL only while that transaction is still open.
    """

    __tablename__ = "idempotency_keys"
    __table_args__ = (
        CheckConstraint("octet_length(request_hash) = 32", name="request_hash_is_sha256"),
        CheckConstraint("char_length(key) BETWEEN 1 AND 255", name="key_length"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    # The route name, for example "credits.issue": keys are scoped per endpoint.
    endpoint: Mapped[str] = mapped_column(Text, primary_key=True)
    key: Mapped[str] = mapped_column(Text, primary_key=True)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary)
    response_status: Mapped[int | None] = mapped_column(SmallInteger)
    response_body: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    created_at: Mapped[datetime] = _created_at()
