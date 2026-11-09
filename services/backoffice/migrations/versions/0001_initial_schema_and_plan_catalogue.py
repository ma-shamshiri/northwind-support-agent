"""Initial backoffice schema and the fixed plan catalogue.

Revision ID: 0001
Revises:
Created: 2026-11-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "plans",
        sa.Column("id", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("download_mbps", sa.Integer(), nullable=False),
        sa.Column("upload_mbps", sa.Integer(), nullable=False),
        sa.Column("monthly_price_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "download_mbps > 0 AND upload_mbps > 0", name=op.f("ck_plans_speeds_positive")
        ),
        sa.CheckConstraint("monthly_price_cents > 0", name=op.f("ck_plans_price_positive")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plans")),
    )
    # The catalogue is reference data, not sandbox data: it ships with the schema,
    # survives a data reset, and is the same in every environment. Prices are
    # fictional. Changing the catalogue later means a new migration.
    op.bulk_insert(
        sa.table(
            "plans",
            sa.column("id", sa.Text()),
            sa.column("name", sa.Text()),
            sa.column("download_mbps", sa.Integer()),
            sa.column("upload_mbps", sa.Integer()),
            sa.column("monthly_price_cents", sa.Integer()),
        ),
        [
            {
                "id": "fiber-300",
                "name": "Fiber 300",
                "download_mbps": 300,
                "upload_mbps": 300,
                "monthly_price_cents": 4500,
            },
            {
                "id": "fiber-1000",
                "name": "Fiber 1 Gig",
                "download_mbps": 1000,
                "upload_mbps": 1000,
                "monthly_price_cents": 6500,
            },
            {
                "id": "fiber-2000",
                "name": "Fiber 2 Gig",
                "download_mbps": 2000,
                "upload_mbps": 2000,
                "monthly_price_cents": 9000,
            },
        ],
    )
    op.create_table(
        "service_areas",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("timezone", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_service_areas")),
        sa.UniqueConstraint("code", name=op.f("uq_service_areas_code")),
    )
    op.create_table(
        "accounts",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("customer_name", sa.Text(), nullable=False),
        sa.Column("service_area_id", sa.Uuid(), nullable=False),
        sa.Column("plan_id", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "active",
                "suspended",
                "cancelled",
                name="accountstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("scenario", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "customer_name <> '' AND char_length(customer_name) <= 200",
            name=op.f("ck_accounts_name_length"),
        ),
        sa.CheckConstraint(
            "status IN ('active', 'suspended', 'cancelled')", name=op.f("ck_accounts_status_valid")
        ),
        sa.ForeignKeyConstraint(["plan_id"], ["plans.id"], name=op.f("fk_accounts_plan_id_plans")),
        sa.ForeignKeyConstraint(
            ["service_area_id"],
            ["service_areas.id"],
            name=op.f("fk_accounts_service_area_id_service_areas"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_accounts")),
    )
    op.create_index(
        op.f("ix_accounts_service_area_id"), "accounts", ["service_area_id"], unique=False
    )
    op.create_table(
        "appointment_slots",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("service_area_id", sa.Uuid(), nullable=False),
        sa.Column("starts_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ends_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "ends_at > starts_at", name=op.f("ck_appointment_slots_ends_after_start")
        ),
        sa.ForeignKeyConstraint(
            ["service_area_id"],
            ["service_areas.id"],
            name=op.f("fk_appointment_slots_service_area_id_service_areas"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appointment_slots")),
        sa.UniqueConstraint(
            "service_area_id",
            "starts_at",
            name=op.f("uq_appointment_slots_service_area_id_starts_at"),
        ),
    )
    op.create_table(
        "outages",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("service_area_id", sa.Uuid(), nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "investigating",
                "identified",
                "resolved",
                name="outagestatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'resolved') = (ended_at IS NOT NULL)",
            name=op.f("ck_outages_resolved_has_end"),
        ),
        sa.CheckConstraint(
            "status IN ('investigating', 'identified', 'resolved')",
            name=op.f("ck_outages_status_valid"),
        ),
        sa.CheckConstraint("ended_at > started_at", name=op.f("ck_outages_ends_after_start")),
        sa.ForeignKeyConstraint(
            ["service_area_id"],
            ["service_areas.id"],
            name=op.f("fk_outages_service_area_id_service_areas"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_outages")),
    )
    op.create_index(
        op.f("ix_outages_service_area_id"), "outages", ["service_area_id"], unique=False
    )
    op.create_table(
        "appointment_slot_seats",
        sa.Column("slot_id", sa.Uuid(), nullable=False),
        sa.Column("seat_no", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("seat_no >= 1", name=op.f("ck_appointment_slot_seats_seat_no_positive")),
        sa.ForeignKeyConstraint(
            ["slot_id"],
            ["appointment_slots.id"],
            name=op.f("fk_appointment_slot_seats_slot_id_appointment_slots"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("slot_id", "seat_no", name=op.f("pk_appointment_slot_seats")),
    )
    op.create_table(
        "devices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("model", sa.Text(), nullable=False),
        sa.Column("serial_number", sa.Text(), nullable=False),
        sa.Column("installed_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_devices_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_devices")),
        sa.UniqueConstraint(
            "account_id", "serial_number", name=op.f("uq_devices_account_id_serial_number")
        ),
    )
    op.create_table(
        "idempotency_keys",
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("key", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.LargeBinary(), nullable=False),
        sa.Column("response_status", sa.SmallInteger(), nullable=True),
        sa.Column("response_body", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "char_length(key) BETWEEN 1 AND 255", name=op.f("ck_idempotency_keys_key_length")
        ),
        sa.CheckConstraint(
            "octet_length(request_hash) = 32",
            name=op.f("ck_idempotency_keys_request_hash_is_sha256"),
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_idempotency_keys_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("account_id", "endpoint", "key", name=op.f("pk_idempotency_keys")),
    )
    op.create_table(
        "invoices",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("period_start", sa.Date(), nullable=False),
        sa.Column("period_end", sa.Date(), nullable=False),
        sa.Column("issued_on", sa.Date(), nullable=False),
        sa.Column("due_on", sa.Date(), nullable=False),
        sa.Column(
            "status",
            sa.Enum("open", "paid", name="invoicestatus", native_enum=False, length=32),
            nullable=False,
        ),
        sa.CheckConstraint("status IN ('open', 'paid')", name=op.f("ck_invoices_status_valid")),
        sa.CheckConstraint("due_on >= issued_on", name=op.f("ck_invoices_due_after_issue")),
        sa.CheckConstraint("period_end > period_start", name=op.f("ck_invoices_period_valid")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_invoices_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoices")),
        sa.UniqueConstraint(
            "account_id", "period_start", name=op.f("uq_invoices_account_id_period_start")
        ),
        sa.UniqueConstraint("id", "account_id", name=op.f("uq_invoices_id_account_id")),
    )
    op.create_table(
        "plan_changes",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("from_plan_id", sa.Text(), nullable=False),
        sa.Column("to_plan_id", sa.Text(), nullable=False),
        sa.Column("effective_on", sa.Date(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("from_plan_id <> to_plan_id", name=op.f("ck_plan_changes_plan_differs")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_plan_changes_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["from_plan_id"], ["plans.id"], name=op.f("fk_plan_changes_from_plan_id_plans")
        ),
        sa.ForeignKeyConstraint(
            ["to_plan_id"], ["plans.id"], name=op.f("fk_plan_changes_to_plan_id_plans")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_plan_changes")),
    )
    op.create_index(
        op.f("ix_plan_changes_account_id_created_at"),
        "plan_changes",
        ["account_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "appointments",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("slot_id", sa.Uuid(), nullable=False),
        sa.Column("seat_no", sa.SmallInteger(), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "booked",
                "cancelled",
                "completed",
                name="appointmentstatus",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("reason", sa.Text(), nullable=False),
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
            "status IN ('booked', 'cancelled', 'completed')",
            name=op.f("ck_appointments_status_valid"),
        ),
        sa.CheckConstraint(
            "char_length(reason) <= 500", name=op.f("ck_appointments_reason_length")
        ),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_appointments_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["slot_id", "seat_no"],
            ["appointment_slot_seats.slot_id", "appointment_slot_seats.seat_no"],
            name=op.f("fk_appointments_slot_id_appointment_slot_seats"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_appointments")),
    )
    op.create_index(
        op.f("ix_appointments_account_id_created_at"),
        "appointments",
        ["account_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "uq_appointments_booked_account",
        "appointments",
        ["account_id"],
        unique=True,
        postgresql_where=sa.text("status = 'booked'"),
    )
    op.create_index(
        "uq_appointments_booked_seat",
        "appointments",
        ["slot_id", "seat_no"],
        unique=True,
        postgresql_where=sa.text("status = 'booked'"),
    )
    op.create_table(
        "connection_events",
        sa.Column("id", sa.BigInteger(), sa.Identity(always=False), nullable=False),
        sa.Column("device_id", sa.Uuid(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "kind",
            sa.Enum(
                "connected",
                "disconnected",
                name="connectioneventkind",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.CheckConstraint(
            "kind IN ('connected', 'disconnected')", name=op.f("ck_connection_events_kind_valid")
        ),
        sa.ForeignKeyConstraint(
            ["device_id"],
            ["devices.id"],
            name=op.f("fk_connection_events_device_id_devices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_connection_events")),
    )
    op.create_index(
        op.f("ix_connection_events_device_id_occurred_at"),
        "connection_events",
        ["device_id", "occurred_at"],
        unique=False,
    )
    op.create_table(
        "credits",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.Column(
            "reason_code",
            sa.Enum(
                "outage",
                "service_issue",
                "billing_error",
                "goodwill",
                name="creditreason",
                native_enum=False,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("note", sa.Text(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "reason_code IN ('outage', 'service_issue', 'billing_error', 'goodwill')",
            name=op.f("ck_credits_reason_code_valid"),
        ),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_credits_amount_positive")),
        sa.CheckConstraint("char_length(note) <= 500", name=op.f("ck_credits_note_length")),
        sa.ForeignKeyConstraint(
            ["account_id"],
            ["accounts.id"],
            name=op.f("fk_credits_account_id_accounts"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["invoice_id", "account_id"],
            ["invoices.id", "invoices.account_id"],
            name=op.f("fk_credits_invoice_id_invoices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_credits")),
    )
    op.create_index(
        op.f("ix_credits_account_id_created_at"),
        "credits",
        ["account_id", "created_at"],
        unique=False,
    )
    op.create_table(
        "invoice_lines",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("invoice_id", sa.Uuid(), nullable=False),
        sa.Column(
            "kind",
            sa.Enum("recurring", "one_off", name="invoicelinekind", native_enum=False, length=32),
            nullable=False,
        ),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("amount_cents", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "kind IN ('recurring', 'one_off')", name=op.f("ck_invoice_lines_kind_valid")
        ),
        sa.CheckConstraint("amount_cents > 0", name=op.f("ck_invoice_lines_amount_positive")),
        sa.ForeignKeyConstraint(
            ["invoice_id"],
            ["invoices.id"],
            name=op.f("fk_invoice_lines_invoice_id_invoices"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_invoice_lines")),
    )
    op.create_index(
        op.f("ix_invoice_lines_invoice_id"), "invoice_lines", ["invoice_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_invoice_lines_invoice_id"), table_name="invoice_lines")
    op.drop_table("invoice_lines")
    op.drop_index(op.f("ix_credits_account_id_created_at"), table_name="credits")
    op.drop_table("credits")
    op.drop_index(
        op.f("ix_connection_events_device_id_occurred_at"), table_name="connection_events"
    )
    op.drop_table("connection_events")
    op.drop_index(
        "uq_appointments_booked_seat",
        table_name="appointments",
        postgresql_where=sa.text("status = 'booked'"),
    )
    op.drop_index(
        "uq_appointments_booked_account",
        table_name="appointments",
        postgresql_where=sa.text("status = 'booked'"),
    )
    op.drop_index(op.f("ix_appointments_account_id_created_at"), table_name="appointments")
    op.drop_table("appointments")
    op.drop_index(op.f("ix_plan_changes_account_id_created_at"), table_name="plan_changes")
    op.drop_table("plan_changes")
    op.drop_table("invoices")
    op.drop_table("idempotency_keys")
    op.drop_table("devices")
    op.drop_table("appointment_slot_seats")
    op.drop_index(op.f("ix_outages_service_area_id"), table_name="outages")
    op.drop_table("outages")
    op.drop_table("appointment_slots")
    op.drop_index(op.f("ix_accounts_service_area_id"), table_name="accounts")
    op.drop_table("accounts")
    op.drop_table("service_areas")
    op.drop_table("plans")
