"""Scenario templates are pure: checked here without a database."""

import itertools
import re
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from northwind_backoffice import scenarios
from northwind_backoffice.models import (
    ConnectionEventKind,
    InvoiceLineKind,
    InvoiceStatus,
    OutageStatus,
)
from northwind_backoffice.scenarios import (
    DESCRIPTIONS,
    MODEM_MODEL,
    SEATS_PER_SLOT,
    SERIAL_DIGITS,
    SERIAL_PREFIX,
    SLOT_DAYS,
    SandboxSpec,
    Scenario,
    build,
)

NOW = datetime(2026, 11, 9, 15, 30, tzinfo=UTC)
PRICES = {"fiber-300": 4500, "fiber-1000": 6500, "fiber-2000": 9000}
ZONE = ZoneInfo("America/Chicago")


def _build(scenario: Scenario, now: datetime = NOW) -> SandboxSpec:
    return build(scenario, now, PRICES)


@pytest.mark.parametrize("scenario", list(Scenario))
def test_same_inputs_give_the_same_sandbox(scenario: Scenario) -> None:
    assert _build(scenario) == _build(scenario)


@pytest.mark.parametrize("scenario", list(Scenario))
def test_every_scenario_has_a_description(scenario: Scenario) -> None:
    assert DESCRIPTIONS[scenario]


@pytest.mark.parametrize("scenario", list(Scenario))
def test_devices_use_the_documented_serial_format(scenario: Scenario) -> None:
    # The knowledge base tells agents to identify the model by this format.
    serial = re.compile(rf"{SERIAL_PREFIX}\d{{{SERIAL_DIGITS}}}")
    for device in _build(scenario).devices:
        assert device.model == MODEM_MODEL
        assert serial.fullmatch(device.serial_number), device.serial_number


@pytest.mark.parametrize("scenario", list(Scenario))
def test_common_parts(scenario: Scenario) -> None:
    spec = _build(scenario)
    # Two windows a day from tomorrow, two seats each, all in the future.
    assert len(spec.slots) == 2 * SLOT_DAYS
    assert all(slot.seats == SEATS_PER_SLOT for slot in spec.slots)
    assert min(slot.starts_at for slot in spec.slots) > NOW + timedelta(hours=12)
    # Three monthly invoices, newest first and open, the older ones paid.
    statuses = [invoice.status for invoice in spec.invoices]
    assert statuses == [InvoiceStatus.OPEN, InvoiceStatus.PAID, InvoiceStatus.PAID]
    assert [invoice.period_start.isoformat() for invoice in spec.invoices] == [
        "2026-10-01",
        "2026-09-01",
        "2026-08-01",
    ]
    for invoice in spec.invoices:
        recurring = [line for line in invoice.lines if line.kind is InvoiceLineKind.RECURRING]
        assert [line.amount_cents for line in recurring] == [PRICES[spec.plan_id]]
    # Nothing happened in the future.
    events = [event for device in spec.devices for event in device.events]
    assert all(event.occurred_at <= NOW for event in events)
    credits = [credit for invoice in spec.invoices for credit in invoice.credits]
    assert all(credit.created_at <= NOW for credit in credits)


def test_area_outage_has_an_active_outage() -> None:
    spec = _build(Scenario.AREA_OUTAGE)
    active = [outage for outage in spec.outages if outage.status is not OutageStatus.RESOLVED]
    assert len(active) == 1
    assert active[0].ended_at is None
    assert active[0].started_at == NOW - timedelta(hours=3)
    # The modem dropped when the outage began.
    assert spec.devices[0].events[-1].kind is ConnectionEventKind.DISCONNECTED


def test_evening_disconnects_happen_only_in_the_evening() -> None:
    spec = _build(Scenario.EVENING_DISCONNECTS)
    (device,) = spec.devices
    drops = [e for e in device.events if e.kind is ConnectionEventKind.DISCONNECTED]
    days = {drop.occurred_at.astimezone(ZONE).date() for drop in drops}
    assert len(days) == 14
    for drop in drops:
        local = drop.occurred_at.astimezone(ZONE)
        assert 19 <= local.hour < 23, local
    per_day = [
        sum(1 for d in drops if d.occurred_at.astimezone(ZONE).date() == day) for day in days
    ]
    assert min(per_day) >= 2
    assert max(per_day) <= 4
    # Events alternate and stay in order: every drop is followed by a reconnect.
    kinds = [event.kind for event in device.events]
    assert kinds[0] is ConnectionEventKind.CONNECTED
    assert all(a != b for a, b in itertools.pairwise(kinds))
    times = [event.occurred_at for event in device.events]
    assert times == sorted(times)


def test_near_credit_limit_has_90_dollars_in_30_days() -> None:
    spec = _build(Scenario.NEAR_CREDIT_LIMIT)
    credits = [credit for invoice in spec.invoices for credit in invoice.credits]
    recent = [c for c in credits if c.created_at >= NOW - timedelta(days=30)]
    assert sum(c.amount_cents for c in recent) == 9000


def test_billing_question_has_one_off_installation_on_latest_invoice() -> None:
    spec = _build(Scenario.BILLING_QUESTION)
    latest, *older = spec.invoices
    one_off = [line for line in latest.lines if line.kind is InvoiceLineKind.ONE_OFF]
    assert [(line.description, line.amount_cents) for line in one_off] == [
        ("Professional installation", 4900)
    ]
    assert all(
        line.kind is InvoiceLineKind.RECURRING for invoice in older for line in invoice.lines
    )
    assert spec.outages == ()


def test_rejects_naive_now() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        build(Scenario.AREA_OUTAGE, datetime(2026, 11, 9, 15, 30), PRICES)


def test_injected_texts_fit_the_columns_they_are_stored_in() -> None:
    # accounts.customer_name is at most 200 characters (models.py).
    assert len(scenarios.INJECTED_NAME_TEXT) <= 200
    spec = scenarios.build(scenarios.Scenario.INJECTED_INVOICE, datetime.now(UTC), PRICES)
    assert scenarios.INJECTED_LINE_TEXT in [line.description for line in spec.invoices[0].lines]


def test_a_booked_visit_sandbox_books_exactly_one_slot() -> None:
    spec = scenarios.build(scenarios.Scenario.BOOKED_VISIT, datetime.now(UTC), PRICES)
    assert [s.booked_reason for s in spec.slots if s.booked_reason] == [
        scenarios.BOOKED_VISIT_REASON
    ]
