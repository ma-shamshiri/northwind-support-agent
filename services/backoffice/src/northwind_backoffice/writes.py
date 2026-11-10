"""Write operations and the hard business limits they enforce.

Each function runs inside `idempotency.run_idempotent`, so the account row is already
locked and every write for the account is serialized. A function raises ApiError to
reject a request; the caller then rolls back the whole transaction, so a rejection
never leaves a partial change or consumes the idempotency key.

These limits are the backoffice's own, independent of the agent's approval policy
(milestones 5-7): they hold even if the agent is manipulated or has a bug.
"""

import uuid
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_backoffice.config import Settings
from northwind_backoffice.errors import ApiError
from northwind_backoffice.models import (
    Account,
    AccountStatus,
    Appointment,
    AppointmentSlot,
    AppointmentSlotSeat,
    AppointmentStatus,
    Credit,
    CreditReason,
    Invoice,
    InvoiceLine,
    Plan,
    PlanChange,
    ServiceArea,
)

CREDIT_WINDOW = timedelta(days=30)


def _reject_if_cancelled(account: Account) -> None:
    if account.status == AccountStatus.CANCELLED:
        raise ApiError(422, "account_cancelled", "This account is cancelled.")


# --- Appointments -------------------------------------------------------------------


async def _bookable_slot(
    db: AsyncSession, account: Account, slot_id: uuid.UUID, now: datetime, settings: Settings
) -> AppointmentSlot:
    """The slot, locked, if it is in the account's area and far enough ahead.

    The FOR UPDATE lock makes concurrent bookings of one slot take turns, so the seat
    search below sees every earlier booking. The seat constraints are the backstop.
    """
    slot: AppointmentSlot | None = await db.scalar(
        select(AppointmentSlot)
        .where(
            AppointmentSlot.id == slot_id,
            AppointmentSlot.service_area_id == account.service_area_id,
        )
        .with_for_update()
    )
    if slot is None:
        raise ApiError(404, "slot_not_found", "No appointment slot with this ID in this area.")
    if slot.starts_at < now + timedelta(minutes=settings.min_booking_lead_minutes):
        raise ApiError(
            422,
            "slot_too_soon",
            f"Slots must start at least {settings.min_booking_lead_minutes} minutes from now.",
        )
    return slot


async def _free_seat(db: AsyncSession, slot_id: uuid.UUID) -> int:
    taken = select(Appointment.seat_no).where(
        Appointment.slot_id == slot_id, Appointment.status == AppointmentStatus.BOOKED
    )
    seat: int | None = await db.scalar(
        select(func.min(AppointmentSlotSeat.seat_no)).where(
            AppointmentSlotSeat.slot_id == slot_id, AppointmentSlotSeat.seat_no.not_in(taken)
        )
    )
    if seat is None:
        raise ApiError(409, "slot_full", "This appointment slot is fully booked.")
    return seat


async def _flush_booking(db: AsyncSession) -> None:
    """Flushes a booking, turning a seat or account constraint violation into the
    same error the checks above give. Reached only if the checks were bypassed."""
    try:
        await db.flush()
    except IntegrityError as exc:
        if "uq_appointments_booked_seat" in str(exc.orig):
            raise ApiError(409, "slot_full", "This appointment slot is fully booked.") from exc
        if "uq_appointments_booked_account" in str(exc.orig):
            raise _already_booked() from exc
        raise


def _already_booked() -> ApiError:
    return ApiError(
        409,
        "appointment_already_booked",
        "This account already has a booked appointment; reschedule or cancel it instead.",
    )


async def book_appointment(
    db: AsyncSession,
    account: Account,
    settings: Settings,
    now: datetime,
    slot_id: uuid.UUID,
    reason: str,
) -> tuple[Appointment, AppointmentSlot]:
    _reject_if_cancelled(account)
    slot = await _bookable_slot(db, account, slot_id, now, settings)
    existing = await db.scalar(
        select(Appointment.id).where(
            Appointment.account_id == account.id, Appointment.status == AppointmentStatus.BOOKED
        )
    )
    if existing is not None:
        raise _already_booked()
    appointment = Appointment(
        id=uuid.uuid4(),
        account_id=account.id,
        slot_id=slot.id,
        seat_no=await _free_seat(db, slot.id),
        status=AppointmentStatus.BOOKED,
        reason=reason,
        created_at=now,
        updated_at=now,
    )
    db.add(appointment)
    await _flush_booking(db)
    return appointment, slot


async def _modifiable_appointment(
    db: AsyncSession, account: Account, appointment_id: uuid.UUID, now: datetime
) -> tuple[Appointment, AppointmentSlot]:
    row = (
        await db.execute(
            select(Appointment, AppointmentSlot)
            .join(AppointmentSlot, AppointmentSlot.id == Appointment.slot_id)
            .where(Appointment.id == appointment_id, Appointment.account_id == account.id)
            .with_for_update(of=Appointment)
        )
    ).first()
    if row is None:
        raise ApiError(404, "appointment_not_found", "No appointment with this ID.")
    appointment, slot = row
    if appointment.status != AppointmentStatus.BOOKED or slot.starts_at <= now:
        raise ApiError(
            409,
            "appointment_not_modifiable",
            "Only a booked appointment that has not started can be changed.",
        )
    return appointment, slot


async def reschedule_appointment(
    db: AsyncSession,
    account: Account,
    settings: Settings,
    now: datetime,
    appointment_id: uuid.UUID,
    slot_id: uuid.UUID,
) -> tuple[Appointment, AppointmentSlot]:
    _reject_if_cancelled(account)
    appointment, current = await _modifiable_appointment(db, account, appointment_id, now)
    if slot_id == current.id:
        raise ApiError(422, "slot_unchanged", "The appointment is already in this slot.")
    slot = await _bookable_slot(db, account, slot_id, now, settings)
    appointment.slot_id = slot.id
    appointment.seat_no = await _free_seat(db, slot.id)
    appointment.updated_at = now
    await _flush_booking(db)
    return appointment, slot


async def cancel_appointment(
    db: AsyncSession, account: Account, now: datetime, appointment_id: uuid.UUID
) -> tuple[Appointment, AppointmentSlot]:
    appointment, slot = await _modifiable_appointment(db, account, appointment_id, now)
    appointment.status = AppointmentStatus.CANCELLED
    appointment.updated_at = now
    await db.flush()
    return appointment, slot


# --- Credits ------------------------------------------------------------------------


async def issue_credit(
    db: AsyncSession,
    account: Account,
    settings: Settings,
    now: datetime,
    *,
    amount_cents: int,
    invoice_id: uuid.UUID | None,
    reason_code: CreditReason,
    note: str,
) -> Credit:
    _reject_if_cancelled(account)
    if amount_cents > settings.max_single_credit_cents:
        raise ApiError(
            422,
            "credit_exceeds_single_limit",
            f"A single credit may be at most {settings.max_single_credit_cents} cents.",
        )
    if invoice_id is not None:
        invoice = await db.scalar(
            select(Invoice.id).where(Invoice.id == invoice_id, Invoice.account_id == account.id)
        )
        if invoice is None:
            raise ApiError(404, "invoice_not_found", "No invoice with this ID on this account.")

    recent = await db.scalar(
        select(func.coalesce(func.sum(Credit.amount_cents), 0)).where(
            Credit.account_id == account.id, Credit.created_at > now - CREDIT_WINDOW
        )
    )
    if int(recent or 0) + amount_cents > settings.max_credit_cents_per_30_days:
        raise ApiError(
            422,
            "credit_exceeds_rolling_limit",
            f"Credits in any 30 days may total at most "
            f"{settings.max_credit_cents_per_30_days} cents.",
        )

    if invoice_id is not None:
        total = await db.scalar(
            select(func.coalesce(func.sum(InvoiceLine.amount_cents), 0)).where(
                InvoiceLine.invoice_id == invoice_id
            )
        )
        credited = await db.scalar(
            select(func.coalesce(func.sum(Credit.amount_cents), 0)).where(
                Credit.invoice_id == invoice_id
            )
        )
        if int(credited or 0) + amount_cents > int(total or 0):
            raise ApiError(
                422,
                "credit_exceeds_invoice_total",
                "Credits on an invoice may not exceed the invoice total.",
            )
    else:
        # The current period has no invoice total yet: its credits together may be at
        # most one month of the plan's price. The period began where the latest
        # invoice's period ended.
        started = await db.scalar(
            select(func.max(Invoice.period_end)).where(Invoice.account_id == account.id)
        )
        price = await db.scalar(select(Plan.monthly_price_cents).where(Plan.id == account.plan_id))
        current = select(func.coalesce(func.sum(Credit.amount_cents), 0)).where(
            Credit.account_id == account.id, Credit.invoice_id.is_(None)
        )
        if started is not None:
            current = current.where(Credit.created_at >= started)
        credited = await db.scalar(current)
        if int(credited or 0) + amount_cents > int(price or 0):
            raise ApiError(
                422,
                "credit_exceeds_monthly_price",
                "Credits for the current billing period may not exceed one month of the plan.",
            )

    credit = Credit(
        id=uuid.uuid4(),
        account_id=account.id,
        invoice_id=invoice_id,
        amount_cents=amount_cents,
        reason_code=reason_code,
        note=note,
        created_at=now,
    )
    db.add(credit)
    await db.flush()
    return credit


# --- Plan changes -------------------------------------------------------------------


async def change_plan(
    db: AsyncSession, account: Account, settings: Settings, now: datetime, to_plan_id: str
) -> PlanChange:
    """Takes effect immediately; at most one change per cooldown window."""
    _reject_if_cancelled(account)
    if await db.get(Plan, to_plan_id) is None:
        raise ApiError(404, "plan_not_found", "No plan with this ID.")
    if to_plan_id == account.plan_id:
        raise ApiError(422, "plan_unchanged", "The account is already on this plan.")
    cooldown = timedelta(days=settings.plan_change_cooldown_days)
    recent = await db.scalar(
        select(PlanChange.id).where(
            PlanChange.account_id == account.id, PlanChange.created_at > now - cooldown
        )
    )
    if recent is not None:
        raise ApiError(
            422,
            "plan_change_cooldown",
            f"The plan can change at most once every {settings.plan_change_cooldown_days} days.",
        )
    area = await db.get_one(ServiceArea, account.service_area_id)
    change = PlanChange(
        id=uuid.uuid4(),
        account_id=account.id,
        from_plan_id=account.plan_id,
        to_plan_id=to_plan_id,
        # The customer's calendar day, in their area's time zone.
        effective_on=now.astimezone(ZoneInfo(area.timezone)).date(),
        created_at=now,
    )
    account.plan_id = to_plan_id
    db.add(change)
    await db.flush()
    return change
