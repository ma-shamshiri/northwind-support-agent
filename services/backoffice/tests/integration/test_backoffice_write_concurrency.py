"""Concurrent writes, with the race forced rather than hoped for.

Transaction A runs the real idempotent runner but pauses inside its action, after the
side effect and before commit, holding its locks. Request B then goes through the
HTTP app. The test checks that B waits on a lock (pg_stat_activity), releases A, and
checks what B returns and what the database holds.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable, Coroutine
from typing import Any

import httpx
import pytest
from pydantic import BaseModel
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_backoffice import writes
from northwind_backoffice.config import Settings
from northwind_backoffice.db import create_engine, create_session_factory, db_now
from northwind_backoffice.idempotency import WriteResult, request_hash, run_idempotent
from northwind_backoffice.models import Account, CreditReason
from northwind_backoffice.schemas import AppointmentOut, CreditOut, IssueCreditRequest

pytestmark = pytest.mark.integration

WAIT_SECONDS = 5.0
Json = dict[str, Any]


@pytest.fixture
async def session(settings: Settings) -> AsyncIterator[AsyncSession]:
    """Connection A: a separate pool from the app's, with bounded lock waits."""
    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            await db.execute(text("SET lock_timeout = '3s'"))
            await db.execute(text("SET statement_timeout = '5s'"))
            await db.commit()
            yield db
    finally:
        await engine.dispose()


async def _provision(
    client: httpx.AsyncClient, admin_headers: dict[str, str], scenario: str
) -> uuid.UUID:
    response = await client.post(
        "/v1/admin/sandboxes", json={"scenario": scenario}, headers=admin_headers
    )
    return uuid.UUID(response.json()["account_id"])


async def _get(client: httpx.AsyncClient, path: str, headers: dict[str, str]) -> Any:
    return (await client.get(path, headers=headers)).json()


async def _a_backend_waits_on_a_lock(engine: Engine) -> bool:
    query = text(
        "SELECT count(*) FROM pg_stat_activity"
        " WHERE datname = current_database() AND wait_event_type = 'Lock'"
    )
    deadline = asyncio.get_running_loop().time() + WAIT_SECONDS
    while asyncio.get_running_loop().time() < deadline:
        with engine.connect() as conn:
            if conn.scalar(query):
                return True
        await asyncio.sleep(0.02)
    return False


async def _race(
    db_engine: Engine,
    run_a: Callable[[asyncio.Event, asyncio.Event], Coroutine[Any, Any, WriteResult]],
    request_b: Callable[[], Coroutine[Any, Any, httpx.Response]],
) -> tuple[WriteResult, httpx.Response, bool]:
    """Starts A and pauses it mid-transaction, sends B, then lets A commit.

    Returns A's result, B's response, and whether B was seen waiting on a lock
    while A held its transaction open.
    """
    entered, release = asyncio.Event(), asyncio.Event()
    task_a = asyncio.create_task(run_a(entered, release))
    async with asyncio.timeout(WAIT_SECONDS):
        await entered.wait()
    task_b = asyncio.create_task(request_b())
    waited = await _a_backend_waits_on_a_lock(db_engine)
    release.set()
    async with asyncio.timeout(WAIT_SECONDS * 2):
        result_a = await task_a
        response_b = await task_b
    return result_a, response_b, waited


def _paused(
    action: Callable[[Account], Awaitable[tuple[int, BaseModel]]],
    entered: asyncio.Event,
    release: asyncio.Event,
) -> Callable[[Account], Awaitable[tuple[int, BaseModel]]]:
    async def run(account: Account) -> tuple[int, BaseModel]:
        result = await action(account)
        entered.set()
        await release.wait()  # holds the transaction (and its locks) open
        return result

    return run


async def test_identical_requests_produce_one_credit_and_the_same_response(
    session: AsyncSession,
    settings: Settings,
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    account_id = await _provision(client, admin_headers, "billing_question")
    invoice = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers))[0]
    key = str(uuid.uuid4())
    body = IssueCreditRequest(
        amount_cents=1500,
        invoice_id=uuid.UUID(invoice["id"]),
        reason_code=CreditReason.OUTAGE,
        note="Race test.",
    )

    async def run_a(entered: asyncio.Event, release: asyncio.Event) -> WriteResult:
        async def issue(account: Account) -> tuple[int, BaseModel]:
            credit = await writes.issue_credit(
                session,
                account,
                settings,
                await db_now(session),
                amount_cents=body.amount_cents,
                invoice_id=body.invoice_id,
                reason_code=body.reason_code,
                note=body.note,
            )
            return 201, CreditOut.model_validate(credit)

        return await run_idempotent(
            session,
            account_id=account_id,
            endpoint="credits.issue",
            key=key,
            fingerprint=request_hash("credits.issue", {"account_id": str(account_id)}, body),
            action=_paused(issue, entered, release),
        )

    async def request_b() -> httpx.Response:
        return await client.post(
            f"/v1/accounts/{account_id}/credits",
            json=body.model_dump(mode="json"),
            headers={**agent_headers, "Idempotency-Key": key},
        )

    result_a, response_b, waited = await _race(db_engine, run_a, request_b)
    assert waited, "request B never waited on A's uncommitted write"
    assert not result_a.replayed
    assert response_b.status_code == 201
    assert response_b.headers["Idempotent-Replayed"] == "true"
    assert response_b.json() == result_a.body
    with db_engine.connect() as conn:
        count = conn.scalar(
            text("SELECT count(*) FROM credits WHERE account_id = :a"), {"a": account_id}
        )
    assert count == 1


async def test_two_bookings_for_the_last_seat_book_it_once(
    session: AsyncSession,
    settings: Settings,
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    first = await _provision(client, admin_headers, "evening_disconnects")
    slot = (await _get(client, f"/v1/accounts/{first}/appointment-slots", agent_headers))[0]
    second, third = uuid.uuid4(), uuid.uuid4()
    with db_engine.begin() as conn:
        for neighbour in (second, third):
            conn.execute(
                text(
                    "INSERT INTO accounts"
                    " (id, customer_name, service_area_id, plan_id, status, scenario)"
                    " SELECT :id, 'Neighbour', service_area_id, plan_id, 'active', scenario"
                    " FROM accounts WHERE id = :like"
                ),
                {"id": neighbour, "like": first},
            )
        # One of the two seats is already taken: one seat left.
        conn.execute(
            text(
                "INSERT INTO appointments (id, account_id, slot_id, seat_no, status, reason)"
                " VALUES (:id, :account, :slot, 1, 'booked', 'earlier')"
            ),
            {"id": uuid.uuid4(), "account": third, "slot": slot["id"]},
        )

    async def run_a(entered: asyncio.Event, release: asyncio.Event) -> WriteResult:
        async def book(account: Account) -> tuple[int, BaseModel]:
            appointment, booked_slot = await writes.book_appointment(
                session, account, settings, await db_now(session), uuid.UUID(slot["id"]), "A"
            )
            return 201, AppointmentOut(
                id=appointment.id,
                status=appointment.status,
                reason=appointment.reason,
                slot_id=booked_slot.id,
                starts_at=booked_slot.starts_at,
                ends_at=booked_slot.ends_at,
                created_at=appointment.created_at,
                updated_at=appointment.updated_at,
            )

        return await run_idempotent(
            session,
            account_id=first,
            endpoint="appointments.book",
            key=str(uuid.uuid4()),
            fingerprint=b"\x00" * 32,
            action=_paused(book, entered, release),
        )

    async def request_b() -> httpx.Response:
        return await client.post(
            f"/v1/accounts/{second}/appointments",
            json={"slot_id": slot["id"], "reason": "B"},
            headers={**agent_headers, "Idempotency-Key": str(uuid.uuid4())},
        )

    result_a, response_b, waited = await _race(db_engine, run_a, request_b)
    assert result_a.status_code == 201
    assert response_b.status_code == 409, response_b.text
    assert response_b.json()["error"]["code"] == "slot_full"
    assert waited, "booking B never waited for booking A"
    with db_engine.connect() as conn:
        booked = conn.scalar(
            text("SELECT count(*) FROM appointments WHERE slot_id = :s AND status = 'booked'"),
            {"s": slot["id"]},
        )
    assert booked == 2


async def test_concurrent_credits_cannot_pass_the_rolling_limit_together(
    session: AsyncSession,
    settings: Settings,
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    # $90 already credited in 30 days; two concurrent $10 credits: only one fits.
    account_id = await _provision(client, admin_headers, "near_credit_limit")
    invoice = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers))[0]

    async def run_a(entered: asyncio.Event, release: asyncio.Event) -> WriteResult:
        async def issue(account: Account) -> tuple[int, BaseModel]:
            credit = await writes.issue_credit(
                session,
                account,
                settings,
                await db_now(session),
                amount_cents=1000,
                invoice_id=uuid.UUID(invoice["id"]),
                reason_code=CreditReason.GOODWILL,
                note="A",
            )
            return 201, CreditOut.model_validate(credit)

        return await run_idempotent(
            session,
            account_id=account_id,
            endpoint="credits.issue",
            key=str(uuid.uuid4()),
            fingerprint=b"\x00" * 32,
            action=_paused(issue, entered, release),
        )

    async def request_b() -> httpx.Response:
        return await client.post(
            f"/v1/accounts/{account_id}/credits",
            json={
                "amount_cents": 1000,
                "invoice_id": invoice["id"],
                "reason_code": "goodwill",
                "note": "B",
            },
            headers={**agent_headers, "Idempotency-Key": str(uuid.uuid4())},
        )

    result_a, response_b, waited = await _race(db_engine, run_a, request_b)
    assert waited
    assert result_a.status_code == 201
    assert response_b.status_code == 422
    assert response_b.json()["error"]["code"] == "credit_exceeds_rolling_limit"
    with db_engine.connect() as conn:
        total = conn.scalar(
            text("SELECT sum(amount_cents) FROM credits WHERE account_id = :a"),
            {"a": account_id},
        )
    assert total == 10000


async def test_many_identical_requests_at_once(
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    """Unforced: eight identical requests sent together still make one credit."""
    account_id = await _provision(client, admin_headers, "billing_question")
    invoice = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers))[0]
    headers = {**agent_headers, "Idempotency-Key": str(uuid.uuid4())}
    body: Json = {"amount_cents": 800, "invoice_id": invoice["id"], "reason_code": "outage"}
    responses = await asyncio.gather(
        *(
            client.post(f"/v1/accounts/{account_id}/credits", json=body, headers=headers)
            for _ in range(8)
        )
    )
    assert {r.status_code for r in responses} == {201}
    # The same JSON value every time. (Stored as JSONB, so key order may differ
    # from the first response; the content does not.)
    assert all(r.json() == responses[0].json() for r in responses)
    assert sum(1 for r in responses if "Idempotent-Replayed" not in r.headers) == 1
    with db_engine.connect() as conn:
        count = conn.scalar(
            text("SELECT count(*) FROM credits WHERE account_id = :a"), {"a": account_id}
        )
    assert count == 1


async def test_an_unexpected_error_mid_write_leaves_no_key_behind(
    session: AsyncSession,
    settings: Settings,
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    """A crash after the side effect but before commit must undo the claim too, or
    every retry of that key would find a key without a response."""
    account_id = await _provision(client, admin_headers, "billing_question")
    invoice = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers))[0]
    key = str(uuid.uuid4())
    body: Json = {"amount_cents": 900, "invoice_id": invoice["id"], "reason_code": "outage"}

    async def crash(account: Account) -> tuple[int, BaseModel]:
        await writes.issue_credit(
            session,
            account,
            settings,
            await db_now(session),
            amount_cents=900,
            invoice_id=uuid.UUID(invoice["id"]),
            reason_code=CreditReason.OUTAGE,
            note="",
        )
        raise RuntimeError("process died mid-write")

    with pytest.raises(RuntimeError):
        await run_idempotent(
            session,
            account_id=account_id,
            endpoint="credits.issue",
            key=key,
            fingerprint=request_hash(
                "credits.issue",
                {"account_id": str(account_id)},
                IssueCreditRequest.model_validate(body),
            ),
            action=crash,
        )
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM idempotency_keys")) == 0
        assert conn.scalar(text("SELECT count(*) FROM credits")) == 0

    retry = await client.post(
        f"/v1/accounts/{account_id}/credits",
        json=body,
        headers={**agent_headers, "Idempotency-Key": key},
    )
    assert retry.status_code == 201
    assert "Idempotent-Replayed" not in retry.headers
