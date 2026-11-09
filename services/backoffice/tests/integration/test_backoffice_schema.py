"""Database-level guarantees: they hold even if application code has a bug or races.

Rows are inserted with plain SQL, bypassing the application, so each test shows that
the database alone refuses the invalid state.
"""

import uuid
from dataclasses import dataclass

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]


def _execute(engine: Engine, sql: str, **params: object) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


def _count(engine: Engine, table: str) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(text(f"SELECT count(*) FROM {table}")) or 0)  # noqa: S608


@dataclass(frozen=True)
class World:
    area_id: uuid.UUID
    account_id: uuid.UUID
    invoice_id: uuid.UUID
    slot_id: uuid.UUID  # two seats


def _area(engine: Engine) -> uuid.UUID:
    area_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO service_areas (id, code, name, timezone)"
        " VALUES (:id, :code, 'Riverside', 'America/Chicago')",
        id=area_id,
        code=f"riverside-{area_id.hex[:8]}",
    )
    return area_id


def _account(engine: Engine, area_id: uuid.UUID, status: str = "active") -> uuid.UUID:
    account_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO accounts (id, customer_name, service_area_id, plan_id, status, scenario)"
        " VALUES (:id, 'Dana Reyes', :area, 'fiber-300', :status, 'test')",
        id=account_id,
        area=area_id,
        status=status,
    )
    return account_id


def _invoice(engine: Engine, account_id: uuid.UUID) -> uuid.UUID:
    invoice_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO invoices (id, account_id, period_start, period_end, issued_on, due_on, status)"
        " VALUES (:id, :account, '2026-10-01', '2026-11-01', '2026-11-01', '2026-11-15', 'open')",
        id=invoice_id,
        account=account_id,
    )
    return invoice_id


def _slot(engine: Engine, area_id: uuid.UUID, seats: int) -> uuid.UUID:
    slot_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO appointment_slots (id, service_area_id, starts_at, ends_at)"
        " VALUES (:id, :area, now() + interval '1 day', now() + interval '1 day 4 hours')",
        id=slot_id,
        area=area_id,
    )
    for seat in range(1, seats + 1):
        _execute(
            engine,
            "INSERT INTO appointment_slot_seats (slot_id, seat_no) VALUES (:slot, :seat)",
            slot=slot_id,
            seat=seat,
        )
    return slot_id


def _appointment(
    engine: Engine, account_id: uuid.UUID, slot_id: uuid.UUID, seat_no: int, status: str = "booked"
) -> None:
    _execute(
        engine,
        "INSERT INTO appointments (id, account_id, slot_id, seat_no, status, reason)"
        " VALUES (:id, :account, :slot, :seat, :status, 'No signal')",
        id=uuid.uuid4(),
        account=account_id,
        slot=slot_id,
        seat=seat_no,
        status=status,
    )


@pytest.fixture
def world(db_engine: Engine) -> World:
    area_id = _area(db_engine)
    account_id = _account(db_engine, area_id)
    return World(
        area_id=area_id,
        account_id=account_id,
        invoice_id=_invoice(db_engine, account_id),
        slot_id=_slot(db_engine, area_id, seats=2),
    )


def test_plan_catalogue_is_seeded(db_engine: Engine) -> None:
    # clean_database keeps the catalogue: it is reference data, not sandbox data.
    assert _count(db_engine, "plans") == 3


def test_a_seat_holds_one_booked_appointment(db_engine: Engine, world: World) -> None:
    other = _account(db_engine, world.area_id)
    _appointment(db_engine, world.account_id, world.slot_id, seat_no=1)
    with pytest.raises(IntegrityError, match="uq_appointments_booked_seat"):
        _appointment(db_engine, other, world.slot_id, seat_no=1)


def test_a_slot_cannot_exceed_its_seats(db_engine: Engine, world: World) -> None:
    accounts = [_account(db_engine, world.area_id) for _ in range(3)]
    _appointment(db_engine, accounts[0], world.slot_id, seat_no=1)
    _appointment(db_engine, accounts[1], world.slot_id, seat_no=2)
    # There is no seat 3: capacity is the number of seat rows.
    with pytest.raises(IntegrityError, match="fk_appointments_slot_id_appointment_slot_seats"):
        _appointment(db_engine, accounts[2], world.slot_id, seat_no=3)


def test_cancelled_appointments_free_their_seat(db_engine: Engine, world: World) -> None:
    other = _account(db_engine, world.area_id)
    _appointment(db_engine, world.account_id, world.slot_id, seat_no=1, status="cancelled")
    _appointment(db_engine, other, world.slot_id, seat_no=1)


def test_an_account_has_one_booked_appointment(db_engine: Engine, world: World) -> None:
    _appointment(db_engine, world.account_id, world.slot_id, seat_no=1)
    second_slot = _slot(db_engine, world.area_id, seats=1)
    _execute(
        db_engine,
        "UPDATE appointment_slots SET starts_at = starts_at + interval '1 day',"
        " ends_at = ends_at + interval '1 day' WHERE id = :id",
        id=second_slot,
    )
    with pytest.raises(IntegrityError, match="uq_appointments_booked_account"):
        _appointment(db_engine, world.account_id, second_slot, seat_no=1)


def test_credit_cannot_attach_to_another_accounts_invoice(db_engine: Engine, world: World) -> None:
    other = _account(db_engine, world.area_id)
    with pytest.raises(IntegrityError, match="fk_credits_invoice_id_invoices"):
        _execute(
            db_engine,
            "INSERT INTO credits (id, account_id, invoice_id, amount_cents, reason_code, note)"
            " VALUES (:id, :account, :invoice, 500, 'outage', '')",
            id=uuid.uuid4(),
            account=other,
            invoice=world.invoice_id,
        )


@pytest.mark.parametrize(
    ("sql", "constraint"),
    [
        (
            "INSERT INTO credits (id, account_id, invoice_id, amount_cents, reason_code, note)"
            " VALUES (:id, :account, :invoice, 0, 'outage', '')",
            "ck_credits_amount_positive",
        ),
        (
            "INSERT INTO credits (id, account_id, invoice_id, amount_cents, reason_code, note)"
            " VALUES (:id, :account, :invoice, 100, 'because', '')",
            "ck_credits_reason_code_valid",
        ),
        (
            "INSERT INTO invoice_lines (id, invoice_id, kind, description, amount_cents)"
            " VALUES (:id, :invoice, 'one_off', 'Fee', -100)",
            "ck_invoice_lines_amount_positive",
        ),
        (
            "INSERT INTO outages (id, service_area_id, summary, status, started_at)"
            " VALUES (:id, :area, 'Fiber cut', 'resolved', now())",
            "ck_outages_resolved_has_end",
        ),
        (
            "INSERT INTO outages (id, service_area_id, summary, status, started_at, ended_at)"
            " VALUES (:id, :area, 'Fiber cut', 'identified', now(), now() + interval '1 hour')",
            "ck_outages_resolved_has_end",
        ),
        (
            "INSERT INTO plan_changes (id, account_id, from_plan_id, to_plan_id, effective_on)"
            " VALUES (:id, :account, 'fiber-300', 'fiber-300', current_date)",
            "ck_plan_changes_plan_differs",
        ),
        (
            "UPDATE accounts SET status = 'closed' WHERE id = :account",
            "ck_accounts_status_valid",
        ),
        (
            "INSERT INTO idempotency_keys (account_id, endpoint, key, request_hash)"
            " VALUES (:account, 'credits.issue', 'k', '\\x00')",
            "ck_idempotency_keys_request_hash_is_sha256",
        ),
        (
            "INSERT INTO idempotency_keys (account_id, endpoint, key, request_hash)"
            " VALUES (:account, 'credits.issue', '', decode(repeat('00', 32), 'hex'))",
            "ck_idempotency_keys_key_length",
        ),
    ],
)
def test_check_constraints(db_engine: Engine, world: World, sql: str, constraint: str) -> None:
    with pytest.raises(IntegrityError, match=constraint):
        _execute(
            db_engine,
            sql,
            id=uuid.uuid4(),
            account=world.account_id,
            invoice=world.invoice_id,
            area=world.area_id,
        )


def test_idempotency_key_is_unique_per_account_and_endpoint(
    db_engine: Engine, world: World
) -> None:
    sql = (
        "INSERT INTO idempotency_keys (account_id, endpoint, key, request_hash)"
        " VALUES (:account, :endpoint, 'key-1', decode(repeat('00', 32), 'hex'))"
    )
    _execute(db_engine, sql, account=world.account_id, endpoint="credits.issue")
    with pytest.raises(IntegrityError, match="pk_idempotency_keys"):
        _execute(db_engine, sql, account=world.account_id, endpoint="credits.issue")
    # The same key on another endpoint or account is a different request.
    _execute(db_engine, sql, account=world.account_id, endpoint="plans.change")
    other = _account(db_engine, world.area_id)
    _execute(db_engine, sql, account=other, endpoint="credits.issue")


def test_deleting_a_service_area_removes_the_whole_sandbox(db_engine: Engine, world: World) -> None:
    _appointment(db_engine, world.account_id, world.slot_id, seat_no=1)
    device_id = uuid.uuid4()
    _execute(
        db_engine,
        "INSERT INTO devices (id, account_id, model, serial_number, installed_at)"
        " VALUES (:id, :account, 'NW-G5', 'SN1', now())",
        id=device_id,
        account=world.account_id,
    )
    _execute(
        db_engine,
        "INSERT INTO connection_events (device_id, occurred_at, kind)"
        " VALUES (:device, now(), 'connected')",
        device=device_id,
    )
    _execute(
        db_engine,
        "INSERT INTO credits (id, account_id, invoice_id, amount_cents, reason_code, note)"
        " VALUES (:id, :account, :invoice, 500, 'outage', '')",
        id=uuid.uuid4(),
        account=world.account_id,
        invoice=world.invoice_id,
    )
    _execute(db_engine, "DELETE FROM service_areas WHERE id = :id", id=world.area_id)
    for table in (
        "accounts",
        "devices",
        "connection_events",
        "appointment_slots",
        "appointment_slot_seats",
        "appointments",
        "invoices",
        "credits",
    ):
        assert _count(db_engine, table) == 0, table
    assert _count(db_engine, "plans") == 3
