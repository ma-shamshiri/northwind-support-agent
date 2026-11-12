"""Request and response bodies: the backoffice's public contract (see openapi.json).

Responses never expose internal fields such as an account's scenario name: the agent
should see a customer, not a test fixture.
"""

import uuid
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

from northwind_backoffice.models import (
    AccountStatus,
    AppointmentStatus,
    ConnectionEventKind,
    CreditReason,
    InvoiceLineKind,
    InvoiceStatus,
    OutageStatus,
)
from northwind_backoffice.scenarios import Scenario


class _FromOrm(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class PlanOut(_FromOrm):
    id: str
    name: str
    download_mbps: int
    upload_mbps: int
    monthly_price_cents: int


class ServiceAreaOut(_FromOrm):
    code: str
    name: str
    timezone: str


class AccountOut(BaseModel):
    id: uuid.UUID
    customer_name: str
    status: AccountStatus
    created_at: datetime
    plan: PlanOut
    service_area: ServiceAreaOut


class DeviceOut(_FromOrm):
    id: uuid.UUID
    model: str
    serial_number: str
    installed_at: datetime


class ConnectionEventOut(_FromOrm):
    occurred_at: datetime
    kind: ConnectionEventKind


class OutageOut(_FromOrm):
    id: uuid.UUID
    summary: str
    status: OutageStatus
    started_at: datetime
    ended_at: datetime | None


class SlotOut(BaseModel):
    id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    seats_available: int


class AppointmentOut(BaseModel):
    id: uuid.UUID
    status: AppointmentStatus
    reason: str
    slot_id: uuid.UUID
    starts_at: datetime
    ends_at: datetime
    created_at: datetime
    updated_at: datetime


class InvoiceLineOut(_FromOrm):
    kind: InvoiceLineKind
    description: str
    amount_cents: int


class InvoiceOut(BaseModel):
    id: uuid.UUID
    period_start: date
    period_end: date
    issued_on: date
    due_on: date
    status: InvoiceStatus
    total_cents: int
    lines: list[InvoiceLineOut]


class CreditOut(_FromOrm):
    id: uuid.UUID
    # None: the current billing period, not invoiced yet.
    invoice_id: uuid.UUID | None
    amount_cents: int
    reason_code: CreditReason
    note: str
    created_at: datetime


class PlanChangeOut(_FromOrm):
    id: uuid.UUID
    from_plan_id: str
    to_plan_id: str
    effective_on: date


class _Request(BaseModel):
    # Unknown fields are rejected, so a typo cannot silently fall back to a default.
    model_config = ConfigDict(extra="forbid")


class BookAppointmentRequest(_Request):
    slot_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=500)


class RescheduleAppointmentRequest(_Request):
    slot_id: uuid.UUID


class IssueCreditRequest(_Request):
    # Strict: money must be an integer number of cents, never 10.5 or "1000".
    amount_cents: int = Field(gt=0, strict=True)
    # The billing period the credit is for; null (or left out) for the current period.
    invoice_id: uuid.UUID | None = None
    reason_code: CreditReason
    note: str = Field(default="", max_length=500)


class ChangePlanRequest(_Request):
    to_plan_id: str = Field(min_length=1, max_length=64)


class ScenarioOut(BaseModel):
    name: Scenario
    description: str
    # False for evaluation-only scenarios: provisioned only when asked for by name.
    random_choice: bool


class ProvisionSandboxRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scenario: Scenario


class SandboxOut(BaseModel):
    account_id: uuid.UUID
    scenario: Scenario


class SandboxListItem(BaseModel):
    account_id: uuid.UUID
    scenario: str
    created_at: datetime
