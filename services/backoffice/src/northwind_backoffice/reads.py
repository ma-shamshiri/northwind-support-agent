"""Read queries for the agent's routes.

Every query below an account is filtered by that account (or its service area) in
SQL, so an ID belonging to another account behaves exactly like a missing one.
"""

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_backoffice.models import (
    Account,
    Appointment,
    AppointmentSlot,
    AppointmentSlotSeat,
    AppointmentStatus,
    ConnectionEvent,
    Credit,
    Device,
    Invoice,
    InvoiceLine,
    Outage,
    OutageStatus,
    Plan,
    ServiceArea,
)


async def list_plans(db: AsyncSession) -> Sequence[Plan]:
    return (await db.scalars(select(Plan).order_by(Plan.monthly_price_cents))).all()


async def get_account(db: AsyncSession, account_id: uuid.UUID) -> Account | None:
    account: Account | None = await db.get(Account, account_id)
    return account


async def account_details(db: AsyncSession, account: Account) -> tuple[Plan, ServiceArea]:
    plan = await db.get_one(Plan, account.plan_id)
    area = await db.get_one(ServiceArea, account.service_area_id)
    return plan, area


async def list_devices(db: AsyncSession, account_id: uuid.UUID) -> Sequence[Device]:
    return (
        await db.scalars(
            select(Device).where(Device.account_id == account_id).order_by(Device.installed_at)
        )
    ).all()


async def get_device(
    db: AsyncSession, account_id: uuid.UUID, device_id: uuid.UUID
) -> Device | None:
    device: Device | None = await db.scalar(
        select(Device).where(Device.id == device_id, Device.account_id == account_id)
    )
    return device


async def list_connection_events(
    db: AsyncSession, device_id: uuid.UUID, since: datetime, limit: int
) -> Sequence[ConnectionEvent]:
    """Oldest first, from `since` onwards."""
    return (
        await db.scalars(
            select(ConnectionEvent)
            .where(ConnectionEvent.device_id == device_id, ConnectionEvent.occurred_at >= since)
            .order_by(ConnectionEvent.occurred_at, ConnectionEvent.id)
            .limit(limit)
        )
    ).all()


async def list_outages(
    db: AsyncSession, service_area_id: uuid.UUID, resolved_since: datetime
) -> Sequence[Outage]:
    """Unresolved outages, plus those resolved since `resolved_since`; newest first."""
    return (
        await db.scalars(
            select(Outage)
            .where(
                Outage.service_area_id == service_area_id,
                or_(Outage.status != OutageStatus.RESOLVED, Outage.ended_at >= resolved_since),
            )
            .order_by(Outage.started_at.desc())
        )
    ).all()


@dataclass(frozen=True)
class BookableSlot:
    slot: AppointmentSlot
    seats_available: int


async def list_bookable_slots(
    db: AsyncSession, service_area_id: uuid.UUID, earliest: datetime, latest: datetime
) -> list[BookableSlot]:
    """Slots in the area starting in [earliest, latest) with at least one free seat."""
    seats = (
        select(AppointmentSlotSeat.slot_id, func.count().label("seats"))
        .group_by(AppointmentSlotSeat.slot_id)
        .subquery()
    )
    booked = (
        select(Appointment.slot_id, func.count().label("booked"))
        .where(Appointment.status == AppointmentStatus.BOOKED)
        .group_by(Appointment.slot_id)
        .subquery()
    )
    free = (seats.c.seats - func.coalesce(booked.c.booked, 0)).label("free")
    rows = await db.execute(
        select(AppointmentSlot, free)
        .join(seats, seats.c.slot_id == AppointmentSlot.id)
        .outerjoin(booked, booked.c.slot_id == AppointmentSlot.id)
        .where(
            AppointmentSlot.service_area_id == service_area_id,
            AppointmentSlot.starts_at >= earliest,
            AppointmentSlot.starts_at < latest,
            free > 0,
        )
        .order_by(AppointmentSlot.starts_at)
    )
    return [BookableSlot(slot=row[0], seats_available=int(row[1])) for row in rows]


async def list_appointments(
    db: AsyncSession, account_id: uuid.UUID
) -> Sequence[tuple[Appointment, AppointmentSlot]]:
    """Newest first, each with its slot (for the visit window)."""
    result = await db.execute(
        select(Appointment, AppointmentSlot)
        .join(AppointmentSlot, AppointmentSlot.id == Appointment.slot_id)
        .where(Appointment.account_id == account_id)
        .order_by(Appointment.created_at.desc(), Appointment.id)
    )
    return [(appointment, slot) for appointment, slot in result]


@dataclass(frozen=True)
class InvoiceWithLines:
    invoice: Invoice
    lines: Sequence[InvoiceLine]

    @property
    def total_cents(self) -> int:
        return sum(line.amount_cents for line in self.lines)


async def list_invoices(db: AsyncSession, account_id: uuid.UUID) -> list[InvoiceWithLines]:
    """Newest period first; recurring lines before one-off lines."""
    invoices = (
        await db.scalars(
            select(Invoice)
            .where(Invoice.account_id == account_id)
            .order_by(Invoice.period_start.desc())
        )
    ).all()
    lines = (
        await db.scalars(
            select(InvoiceLine)
            .where(InvoiceLine.invoice_id.in_([invoice.id for invoice in invoices]))
            .order_by(InvoiceLine.kind.desc(), InvoiceLine.description)
        )
    ).all()
    by_invoice: dict[uuid.UUID, list[InvoiceLine]] = {invoice.id: [] for invoice in invoices}
    for line in lines:
        by_invoice[line.invoice_id].append(line)
    return [InvoiceWithLines(invoice, by_invoice[invoice.id]) for invoice in invoices]


async def list_credits(db: AsyncSession, account_id: uuid.UUID) -> Sequence[Credit]:
    return (
        await db.scalars(
            select(Credit)
            .where(Credit.account_id == account_id)
            .order_by(Credit.created_at.desc(), Credit.id)
        )
    ).all()
