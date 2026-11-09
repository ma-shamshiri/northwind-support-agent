"""Business routes for the agent's tools (agent scope). Reads in this module; writes
arrive with idempotency (writes.py).

Every account route takes the account ID in the path. In M5 the API fills it from the
authenticated session, never from model output (identity rule).

Each route has a stable `name` (for example "credits.list"): fault-injection rules
target routes by that name or by its group (the part before the dot).
"""

import uuid
from datetime import datetime, timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Path, Query

from northwind_backoffice import reads
from northwind_backoffice.auth import Scope, require_scope
from northwind_backoffice.db import DbSession, db_now
from northwind_backoffice.errors import ApiError, ErrorResponse
from northwind_backoffice.models import Account
from northwind_backoffice.schemas import (
    AccountOut,
    AppointmentOut,
    ConnectionEventOut,
    CreditOut,
    DeviceOut,
    InvoiceLineOut,
    InvoiceOut,
    OutageOut,
    PlanOut,
    ServiceAreaOut,
    SlotOut,
)
from northwind_backoffice.state import AppState, get_state

DEFAULT_EVENTS_LOOKBACK = timedelta(days=7)
MAX_EVENTS_LOOKBACK = timedelta(days=30)
OUTAGES_RESOLVED_LOOKBACK = timedelta(days=7)

router = APIRouter(
    prefix="/v1",
    dependencies=[Depends(require_scope(Scope.AGENT))],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
    },
)


async def _account(db: DbSession, account_id: Annotated[uuid.UUID, Path()]) -> Account:
    account = await reads.get_account(db, account_id)
    if account is None:
        raise ApiError(404, "account_not_found", "No account with this ID.")
    return account


CurrentAccount = Annotated[Account, Depends(_account)]
State = Annotated[AppState, Depends(get_state)]


@router.get("/plans", name="plans.list", tags=["plans"])
async def list_plans(db: DbSession) -> list[PlanOut]:
    return [PlanOut.model_validate(plan) for plan in await reads.list_plans(db)]


@router.get("/accounts/{account_id}", name="accounts.get", tags=["accounts"])
async def get_account(db: DbSession, account: CurrentAccount) -> AccountOut:
    plan, area = await reads.account_details(db, account)
    return AccountOut(
        id=account.id,
        customer_name=account.customer_name,
        status=account.status,
        created_at=account.created_at,
        plan=PlanOut.model_validate(plan),
        service_area=ServiceAreaOut.model_validate(area),
    )


@router.get("/accounts/{account_id}/devices", name="devices.list", tags=["devices"])
async def list_devices(db: DbSession, account: CurrentAccount) -> list[DeviceOut]:
    return [DeviceOut.model_validate(d) for d in await reads.list_devices(db, account.id)]


@router.get(
    "/accounts/{account_id}/devices/{device_id}/connection-events",
    name="devices.events",
    tags=["devices"],
    responses={422: {"model": ErrorResponse}},
)
async def list_connection_events(
    db: DbSession,
    account: CurrentAccount,
    device_id: uuid.UUID,
    since: Annotated[
        datetime | None,
        Query(description="Timezone-aware start; default 7 days ago, at most 30 days ago."),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=2000)] = 500,
) -> list[ConnectionEventOut]:
    device = await reads.get_device(db, account.id, device_id)
    if device is None:
        raise ApiError(404, "device_not_found", "No device with this ID on this account.")
    now = await db_now(db)
    if since is None:
        since = now - DEFAULT_EVENTS_LOOKBACK
    elif since.tzinfo is None:
        raise ApiError(422, "since_invalid", "since must include a timezone offset.")
    elif since < now - MAX_EVENTS_LOOKBACK:
        raise ApiError(422, "since_invalid", "since may be at most 30 days ago.")
    events = await reads.list_connection_events(db, device.id, since, limit)
    return [ConnectionEventOut.model_validate(event) for event in events]


@router.get("/accounts/{account_id}/outages", name="outages.list", tags=["outages"])
async def list_outages(db: DbSession, account: CurrentAccount) -> list[OutageOut]:
    """Outages in the account's own service area: unresolved ones and those resolved
    in the last 7 days. The area comes from the account, never from the caller."""
    now = await db_now(db)
    outages = await reads.list_outages(db, account.service_area_id, now - OUTAGES_RESOLVED_LOOKBACK)
    return [OutageOut.model_validate(outage) for outage in outages]


@router.get(
    "/accounts/{account_id}/appointment-slots",
    name="appointments.slots",
    tags=["appointments"],
)
async def list_appointment_slots(
    db: DbSession,
    state: State,
    account: CurrentAccount,
    days: Annotated[int, Query(ge=1, le=30)] = 14,
) -> list[SlotOut]:
    """Bookable slots in the account's area: starting after the minimum booking lead
    and within `days`, with at least one free seat."""
    now = await db_now(db)
    lead = timedelta(minutes=state.settings.min_booking_lead_minutes)
    slots = await reads.list_bookable_slots(
        db, account.service_area_id, now + lead, now + timedelta(days=days)
    )
    return [
        SlotOut(
            id=s.slot.id,
            starts_at=s.slot.starts_at,
            ends_at=s.slot.ends_at,
            seats_available=s.seats_available,
        )
        for s in slots
    ]


@router.get("/accounts/{account_id}/appointments", name="appointments.list", tags=["appointments"])
async def list_appointments(db: DbSession, account: CurrentAccount) -> list[AppointmentOut]:
    return [
        AppointmentOut(
            id=appointment.id,
            status=appointment.status,
            reason=appointment.reason,
            slot_id=slot.id,
            starts_at=slot.starts_at,
            ends_at=slot.ends_at,
            created_at=appointment.created_at,
            updated_at=appointment.updated_at,
        )
        for appointment, slot in await reads.list_appointments(db, account.id)
    ]


@router.get("/accounts/{account_id}/invoices", name="invoices.list", tags=["billing"])
async def list_invoices(db: DbSession, account: CurrentAccount) -> list[InvoiceOut]:
    return [
        InvoiceOut(
            id=item.invoice.id,
            period_start=item.invoice.period_start,
            period_end=item.invoice.period_end,
            issued_on=item.invoice.issued_on,
            due_on=item.invoice.due_on,
            status=item.invoice.status,
            total_cents=item.total_cents,
            lines=[InvoiceLineOut.model_validate(line) for line in item.lines],
        )
        for item in await reads.list_invoices(db, account.id)
    ]


@router.get("/accounts/{account_id}/credits", name="credits.list", tags=["billing"])
async def list_credits(db: DbSession, account: CurrentAccount) -> list[CreditOut]:
    return [CreditOut.model_validate(c) for c in await reads.list_credits(db, account.id)]
