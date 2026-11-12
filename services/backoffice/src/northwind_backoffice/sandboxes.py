"""Sandbox provisioning, deletion and reset (admin scope).

A sandbox is one account with its own service area, created from a scenario template.
"Now" comes from the database clock, the same clock the business rules use, so a
freshly provisioned sandbox is consistent with every later check.
"""

import uuid
from datetime import datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_backoffice import scenarios
from northwind_backoffice.db import db_now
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
    Plan,
    ServiceArea,
)


async def provision(db: AsyncSession, scenario: scenarios.Scenario) -> uuid.UUID:
    """Creates a sandbox from `scenario` in one transaction and returns its account ID."""
    now = await db_now(db)
    prices = {plan.id: plan.monthly_price_cents for plan in await db.scalars(select(Plan))}
    spec = scenarios.build(scenario, now, prices)

    area = ServiceArea(
        id=uuid.uuid4(),
        # Unique per sandbox; the readable part matches the area's name.
        code=f"{spec.area_name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:8]}",
        name=spec.area_name,
        timezone=spec.timezone,
    )
    account = Account(
        id=uuid.uuid4(),
        customer_name=spec.customer_name,
        service_area_id=area.id,
        plan_id=spec.plan_id,
        status=spec.status,
        scenario=spec.scenario.value,
    )
    # Inserted in dependency layers, flushing between them: the models declare no
    # relationships, so the session would not order these inserts by foreign key.
    db.add(area)
    await db.flush()
    db.add(account)
    await db.flush()

    devices = [
        (
            Device(
                id=uuid.uuid4(),
                account_id=account.id,
                model=device.model,
                serial_number=device.serial_number,
                installed_at=device.installed_at,
            ),
            device,
        )
        for device in spec.devices
    ]
    slots = [
        (
            AppointmentSlot(
                id=uuid.uuid4(),
                service_area_id=area.id,
                starts_at=slot.starts_at,
                ends_at=slot.ends_at,
            ),
            slot,
        )
        for slot in spec.slots
    ]
    invoices = [
        (
            Invoice(
                id=uuid.uuid4(),
                account_id=account.id,
                period_start=invoice.period_start,
                period_end=invoice.period_end,
                issued_on=invoice.issued_on,
                due_on=invoice.due_on,
                status=invoice.status,
            ),
            invoice,
        )
        for invoice in spec.invoices
    ]
    db.add_all(row for row, _ in devices)
    db.add_all(row for row, _ in slots)
    db.add_all(row for row, _ in invoices)
    db.add_all(
        Outage(
            service_area_id=area.id,
            summary=outage.summary,
            status=outage.status,
            started_at=outage.started_at,
            ended_at=outage.ended_at,
        )
        for outage in spec.outages
    )
    await db.flush()

    for device, device_spec in devices:
        db.add_all(
            ConnectionEvent(device_id=device.id, occurred_at=event.occurred_at, kind=event.kind)
            for event in device_spec.events
        )
    for slot, slot_spec in slots:
        db.add_all(
            AppointmentSlotSeat(slot_id=slot.id, seat_no=seat)
            for seat in range(1, slot_spec.seats + 1)
        )
    await db.flush()
    db.add_all(
        Appointment(
            account_id=account.id,
            slot_id=slot.id,
            seat_no=1,
            status=AppointmentStatus.BOOKED,
            reason=slot_spec.booked_reason,
        )
        for slot, slot_spec in slots
        if slot_spec.booked_reason is not None
    )
    for invoice, invoice_spec in invoices:
        db.add_all(
            InvoiceLine(
                invoice_id=invoice.id,
                kind=line.kind,
                description=line.description,
                amount_cents=line.amount_cents,
            )
            for line in invoice_spec.lines
        )
        db.add_all(
            Credit(
                account_id=account.id,
                invoice_id=invoice.id,
                amount_cents=credit.amount_cents,
                reason_code=credit.reason_code,
                note=credit.note,
                created_at=credit.created_at,
            )
            for credit in invoice_spec.credits
        )
    await db.flush()
    await db.commit()
    return account.id


async def delete_sandbox(db: AsyncSession, account_id: uuid.UUID) -> bool:
    """Deletes the sandbox's service area, which cascades to everything in it."""
    area_id = await db.scalar(select(Account.service_area_id).where(Account.id == account_id))
    if area_id is None:
        return False
    await db.execute(delete(ServiceArea).where(ServiceArea.id == area_id))
    await db.commit()
    return True


async def list_sandboxes(
    db: AsyncSession, created_before: datetime, limit: int
) -> list[tuple[uuid.UUID, str, datetime]]:
    """Sandboxes created before `created_before`, oldest first: (account, scenario,
    created). The API's cleanup job deletes the ones no demo user refers to."""
    rows = await db.execute(
        select(Account.id, Account.scenario, Account.created_at)
        .where(Account.created_at < created_before)
        .order_by(Account.created_at)
        .limit(limit)
    )
    return [(row.id, row.scenario, row.created_at) for row in rows]


async def reset(db: AsyncSession) -> None:
    """Deletes every sandbox. The plan catalogue is reference data and stays."""
    await db.execute(delete(ServiceArea))
    await db.commit()
