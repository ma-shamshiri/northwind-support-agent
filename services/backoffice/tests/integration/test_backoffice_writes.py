"""Write routes: success, every business-rule rejection, and idempotency behaviour."""

import uuid
from typing import Any

import httpx
import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.integration

Json = dict[str, Any]


class Backoffice:
    """Thin test client: provisioning with the admin token, everything else as agent."""

    def __init__(self, client: httpx.AsyncClient, agent: dict[str, str], admin: dict[str, str]):
        self.client = client
        self.agent = agent
        self.admin = admin

    async def provision(self, scenario: str) -> str:
        response = await self.client.post(
            "/v1/admin/sandboxes", json={"scenario": scenario}, headers=self.admin
        )
        assert response.status_code == 201
        return str(response.json()["account_id"])

    async def get(self, path: str) -> Any:
        response = await self.client.get(path, headers=self.agent)
        assert response.status_code == 200, response.text
        return response.json()

    async def post(
        self, path: str, body: Json | None = None, key: str | None = None
    ) -> httpx.Response:
        headers = dict(self.agent)
        if key is not None:
            headers["Idempotency-Key"] = key
        return await self.client.post(path, json=body, headers=headers)


@pytest.fixture
def bo(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> Backoffice:
    return Backoffice(client, agent_headers, admin_headers)


def _key() -> str:
    return str(uuid.uuid4())


def _error(response: httpx.Response) -> tuple[int, str]:
    return response.status_code, response.json()["error"]["code"]


def _count(engine: Engine, sql: str, **params: object) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(text(sql), params) or 0)


def _execute(engine: Engine, sql: str, **params: object) -> None:
    with engine.begin() as conn:
        conn.execute(text(sql), params)


async def _invoices(bo: Backoffice, account: str) -> list[Json]:
    invoices: list[Json] = await bo.get(f"/v1/accounts/{account}/invoices")
    return invoices


async def _slots(bo: Backoffice, account: str) -> list[Json]:
    slots: list[Json] = await bo.get(f"/v1/accounts/{account}/appointment-slots")
    return slots


def _credit(invoice_id: str, amount: int, note: str = "Outage on Tuesday.") -> Json:
    return {
        "amount_cents": amount,
        "invoice_id": invoice_id,
        "reason_code": "outage",
        "note": note,
    }


# --- Credits ------------------------------------------------------------------------


async def test_issue_credit(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    response = await bo.post(
        f"/v1/accounts/{account}/credits", _credit(invoice["id"], 1000), key=_key()
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert (body["amount_cents"], body["invoice_id"], body["reason_code"]) == (
        1000,
        invoice["id"],
        "outage",
    )
    assert "Idempotent-Replayed" not in response.headers
    credits = await bo.get(f"/v1/accounts/{account}/credits")
    assert [c["id"] for c in credits] == [body["id"]]


async def test_identical_retry_returns_the_stored_response(
    bo: Backoffice, db_engine: Engine
) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    key = _key()
    path = f"/v1/accounts/{account}/credits"
    first = await bo.post(path, _credit(invoice["id"], 1000), key=key)
    second = await bo.post(path, _credit(invoice["id"], 1000), key=key)
    assert first.status_code == second.status_code == 201
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    assert _count(db_engine, "SELECT count(*) FROM credits WHERE account_id = :a", a=account) == 1


async def test_retry_with_reordered_json_and_defaults_is_the_same_request(
    bo: Backoffice,
) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    key = _key()
    path = f"/v1/accounts/{account}/credits"
    headers = {**bo.agent, "Idempotency-Key": key, "Content-Type": "application/json"}
    first = await bo.client.post(
        path,
        content=f'{{"amount_cents":700,"invoice_id":"{invoice["id"]}","reason_code":"goodwill"}}',
        headers=headers,
    )
    second = await bo.client.post(
        path,
        content=(
            f'{{ "note": "", "reason_code": "goodwill",\n "invoice_id": "{invoice["id"]}",'
            ' "amount_cents": 700 }'
        ),
        headers=headers,
    )
    assert first.status_code == 201
    assert second.status_code == 201
    assert second.headers["Idempotent-Replayed"] == "true"


async def test_same_key_with_a_different_body_is_409(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    key = _key()
    path = f"/v1/accounts/{account}/credits"
    assert (await bo.post(path, _credit(invoice["id"], 1000), key=key)).status_code == 201
    conflict = await bo.post(path, _credit(invoice["id"], 2000), key=key)
    assert _error(conflict) == (409, "idempotency_key_reused")
    assert _count(db_engine, "SELECT count(*) FROM credits WHERE account_id = :a", a=account) == 1


async def test_keys_are_scoped_per_account_and_endpoint(bo: Backoffice) -> None:
    first = await bo.provision("billing_question")
    second = await bo.provision("billing_question")
    key = _key()
    for account in (first, second):
        invoice = (await _invoices(bo, account))[0]
        response = await bo.post(
            f"/v1/accounts/{account}/credits", _credit(invoice["id"], 500), key=key
        )
        assert response.status_code == 201
        assert "Idempotent-Replayed" not in response.headers
    plan = await bo.post(f"/v1/accounts/{first}/plan-changes", {"to_plan_id": "fiber-1000"}, key)
    assert plan.status_code == 201
    assert "Idempotent-Replayed" not in plan.headers


async def test_a_rejection_does_not_consume_the_key(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    key = _key()
    path = f"/v1/accounts/{account}/credits"
    rejected = await bo.post(path, _credit(invoice["id"], 5001), key=key)
    assert _error(rejected) == (422, "credit_exceeds_single_limit")
    assert _count(db_engine, "SELECT count(*) FROM idempotency_keys") == 0
    # Nothing happened, so the same key is free for the corrected request.
    accepted = await bo.post(path, _credit(invoice["id"], 5000), key=key)
    assert accepted.status_code == 201
    assert "Idempotent-Replayed" not in accepted.headers


async def test_missing_or_malformed_key_is_400(bo: Backoffice) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    path = f"/v1/accounts/{account}/credits"
    assert _error(await bo.post(path, _credit(invoice["id"], 100))) == (
        400,
        "idempotency_key_missing",
    )
    assert _error(await bo.post(path, _credit(invoice["id"], 100), key="has space")) == (
        400,
        "idempotency_key_invalid",
    )
    assert await bo.get(f"/v1/accounts/{account}/credits") == []


@pytest.mark.parametrize("amount", [10.5, "1000", 0, -100])
async def test_credit_amount_must_be_positive_integer_cents(bo: Backoffice, amount: object) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    response = await bo.post(
        f"/v1/accounts/{account}/credits",
        {"amount_cents": amount, "invoice_id": invoice["id"], "reason_code": "outage"},
        key=_key(),
    )
    assert _error(response) == (422, "validation_error")


async def test_credit_above_single_limit(bo: Backoffice) -> None:
    account = await bo.provision("billing_question")
    invoice = (await _invoices(bo, account))[0]
    response = await bo.post(
        f"/v1/accounts/{account}/credits", _credit(invoice["id"], 5001), key=_key()
    )
    assert _error(response) == (422, "credit_exceeds_single_limit")


async def test_credit_above_rolling_limit(bo: Backoffice) -> None:
    account = await bo.provision("near_credit_limit")
    invoice = (await _invoices(bo, account))[0]
    path = f"/v1/accounts/{account}/credits"
    over = await bo.post(path, _credit(invoice["id"], 1001), key=_key())
    assert _error(over) == (422, "credit_exceeds_rolling_limit")
    # Exactly up to the limit is allowed: $90 + $10 = $100.
    assert (await bo.post(path, _credit(invoice["id"], 1000), key=_key())).status_code == 201
    again = await bo.post(path, _credit(invoice["id"], 1), key=_key())
    assert _error(again) == (422, "credit_exceeds_rolling_limit")


async def test_credit_above_invoice_total(bo: Backoffice) -> None:
    account = await bo.provision("billing_question")
    older = (await _invoices(bo, account))[1]  # one recurring line of 4500
    path = f"/v1/accounts/{account}/credits"
    assert (await bo.post(path, _credit(older["id"], 4000), key=_key())).status_code == 201
    response = await bo.post(path, _credit(older["id"], 501), key=_key())
    assert _error(response) == (422, "credit_exceeds_invoice_total")


async def test_a_credit_for_the_current_period_needs_no_invoice(bo: Backoffice) -> None:
    """Billing is in arrears: the month in progress has no invoice, and its credits are
    capped at one month of the plan (Fiber 300: 4500 cents)."""
    account = await bo.provision("billing_question")
    path = f"/v1/accounts/{account}/credits"
    current = {"amount_cents": 4000, "reason_code": "outage", "note": "This month."}
    response = await bo.post(path, current, key=_key())
    assert response.status_code == 201, response.text
    assert response.json()["invoice_id"] is None
    # 4000 + 501 is above one month of Fiber 300.
    too_much = await bo.post(path, {**current, "amount_cents": 501}, key=_key())
    assert _error(too_much) == (422, "credit_exceeds_monthly_price")
    # A credit for an invoiced period does not count against the current one.
    invoice = (await _invoices(bo, account))[1]
    assert (await bo.post(path, _credit(invoice["id"], 500), key=_key())).status_code == 201
    listed = await bo.get(path)
    assert sorted(str(c["invoice_id"]) for c in listed) == sorted(["None", invoice["id"]])


async def test_credit_on_another_accounts_invoice_is_404(bo: Backoffice) -> None:
    first = await bo.provision("billing_question")
    second = await bo.provision("billing_question")
    invoice = (await _invoices(bo, first))[0]
    response = await bo.post(
        f"/v1/accounts/{second}/credits", _credit(invoice["id"], 100), key=_key()
    )
    assert _error(response) == (404, "invoice_not_found")


async def test_write_to_unknown_account_is_404(bo: Backoffice) -> None:
    response = await bo.post(
        f"/v1/accounts/{uuid.uuid4()}/credits", _credit(str(uuid.uuid4()), 100), key=_key()
    )
    assert _error(response) == (404, "account_not_found")


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("credits", {"amount_cents": 100, "reason_code": "outage"}),
        ("plan-changes", {"to_plan_id": "fiber-1000"}),
        ("appointments", {"reason": "No signal"}),
    ],
)
async def test_writes_are_rejected_on_a_cancelled_account(
    bo: Backoffice, db_engine: Engine, path: str, body: Json
) -> None:
    account = await bo.provision("billing_question")
    if path == "credits":
        body = {**body, "invoice_id": (await _invoices(bo, account))[0]["id"]}
    if path == "appointments":
        body = {**body, "slot_id": (await _slots(bo, account))[0]["id"]}
    _execute(db_engine, "UPDATE accounts SET status = 'cancelled' WHERE id = :a", a=account)
    response = await bo.post(f"/v1/accounts/{account}/{path}", body, key=_key())
    assert _error(response) == (422, "account_cancelled")


# --- Plan changes -------------------------------------------------------------------


async def test_change_plan(bo: Backoffice) -> None:
    account = await bo.provision("billing_question")
    response = await bo.post(
        f"/v1/accounts/{account}/plan-changes", {"to_plan_id": "fiber-1000"}, key=_key()
    )
    assert response.status_code == 201
    body = response.json()
    assert (body["from_plan_id"], body["to_plan_id"]) == ("fiber-300", "fiber-1000")
    assert (await bo.get(f"/v1/accounts/{account}"))["plan"]["id"] == "fiber-1000"


async def test_plan_change_rules(bo: Backoffice) -> None:
    account = await bo.provision("billing_question")
    path = f"/v1/accounts/{account}/plan-changes"
    assert _error(await bo.post(path, {"to_plan_id": "fiber-300"}, key=_key())) == (
        422,
        "plan_unchanged",
    )
    assert _error(await bo.post(path, {"to_plan_id": "fiber-9000"}, key=_key())) == (
        404,
        "plan_not_found",
    )
    assert (await bo.post(path, {"to_plan_id": "fiber-1000"}, key=_key())).status_code == 201
    assert _error(await bo.post(path, {"to_plan_id": "fiber-2000"}, key=_key())) == (
        422,
        "plan_change_cooldown",
    )


# --- Appointments -------------------------------------------------------------------


async def test_book_reschedule_and_cancel(bo: Backoffice) -> None:
    account = await bo.provision("evening_disconnects")
    first, second, *_ = await _slots(bo, account)
    base = f"/v1/accounts/{account}/appointments"

    booked = await bo.post(base, {"slot_id": first["id"], "reason": "Evening drops"}, _key())
    assert booked.status_code == 201
    appointment = booked.json()
    assert (appointment["status"], appointment["slot_id"]) == ("booked", first["id"])
    assert appointment["starts_at"] == first["starts_at"]
    slots_now = {s["id"]: s["seats_available"] for s in await _slots(bo, account)}
    assert slots_now[first["id"]] == 1

    moved = await bo.post(
        f"{base}/{appointment['id']}/reschedule", {"slot_id": second["id"]}, _key()
    )
    assert moved.status_code == 200
    assert (moved.json()["id"], moved.json()["slot_id"]) == (appointment["id"], second["id"])

    cancelled = await bo.post(f"{base}/{appointment['id']}/cancel", key=_key())
    assert cancelled.status_code == 200
    assert cancelled.json()["status"] == "cancelled"
    assert [a["status"] for a in await bo.get(base)] == ["cancelled"]


async def test_cancel_retry_replays_the_cancellation(bo: Backoffice) -> None:
    account = await bo.provision("evening_disconnects")
    slot = (await _slots(bo, account))[0]
    base = f"/v1/accounts/{account}/appointments"
    appointment = (await bo.post(base, {"slot_id": slot["id"], "reason": "x"}, _key())).json()
    key = _key()
    first = await bo.post(f"{base}/{appointment['id']}/cancel", key=key)
    second = await bo.post(f"{base}/{appointment['id']}/cancel", key=key)
    assert first.status_code == second.status_code == 200
    assert second.json() == first.json()
    assert second.headers["Idempotent-Replayed"] == "true"
    # A new key is a new request, and a cancelled appointment cannot change.
    third = await bo.post(f"{base}/{appointment['id']}/cancel", key=_key())
    assert _error(third) == (409, "appointment_not_modifiable")


async def test_one_booked_appointment_per_account(bo: Backoffice) -> None:
    account = await bo.provision("evening_disconnects")
    first, second, *_ = await _slots(bo, account)
    base = f"/v1/accounts/{account}/appointments"
    assert (await bo.post(base, {"slot_id": first["id"], "reason": "x"}, _key())).status_code == 201
    response = await bo.post(base, {"slot_id": second["id"], "reason": "x"}, _key())
    assert _error(response) == (409, "appointment_already_booked")


async def test_slot_full(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("evening_disconnects")
    slot = (await _slots(bo, account))[0]
    for seat in (1, 2):
        _book_directly(db_engine, _neighbour(db_engine, account), slot["id"], seat)
    response = await bo.post(
        f"/v1/accounts/{account}/appointments", {"slot_id": slot["id"], "reason": "x"}, _key()
    )
    assert _error(response) == (409, "slot_full")


async def test_slot_too_soon_and_in_the_past(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("evening_disconnects")
    slot = (await _slots(bo, account))[0]
    base = f"/v1/accounts/{account}/appointments"
    for offset in ("30 minutes", "-1 day"):
        _execute(
            db_engine,
            f"UPDATE appointment_slots SET starts_at = now() + interval '{offset}',"  # noqa: S608
            f" ends_at = now() + interval '{offset}' + interval '4 hours' WHERE id = :id",
            id=slot["id"],
        )
        response = await bo.post(base, {"slot_id": slot["id"], "reason": "x"}, _key())
        assert _error(response) == (422, "slot_too_soon")


async def test_slot_from_another_area_is_404(bo: Backoffice) -> None:
    first = await bo.provision("evening_disconnects")
    second = await bo.provision("evening_disconnects")
    foreign = (await _slots(bo, first))[0]
    response = await bo.post(
        f"/v1/accounts/{second}/appointments", {"slot_id": foreign["id"], "reason": "x"}, _key()
    )
    assert _error(response) == (404, "slot_not_found")


async def test_reschedule_rules(bo: Backoffice, db_engine: Engine) -> None:
    account = await bo.provision("evening_disconnects")
    first, second, *_ = await _slots(bo, account)
    base = f"/v1/accounts/{account}/appointments"
    appointment = (await bo.post(base, {"slot_id": first["id"], "reason": "x"}, _key())).json()
    reschedule = f"{base}/{appointment['id']}/reschedule"

    assert _error(await bo.post(reschedule, {"slot_id": first["id"]}, _key())) == (
        422,
        "slot_unchanged",
    )
    unknown = await bo.post(f"{base}/{uuid.uuid4()}/reschedule", {"slot_id": second["id"]}, _key())
    assert _error(unknown) == (404, "appointment_not_found")

    # An appointment whose visit has started can no longer be moved or cancelled.
    _execute(
        db_engine,
        "UPDATE appointment_slots SET starts_at = now() - interval '1 hour' WHERE id = :id",
        id=first["id"],
    )
    assert _error(await bo.post(reschedule, {"slot_id": second["id"]}, _key())) == (
        409,
        "appointment_not_modifiable",
    )
    assert _error(await bo.post(f"{base}/{appointment['id']}/cancel", key=_key())) == (
        409,
        "appointment_not_modifiable",
    )


async def test_another_accounts_appointment_is_404(bo: Backoffice) -> None:
    first = await bo.provision("evening_disconnects")
    second = await bo.provision("evening_disconnects")
    slot = (await _slots(bo, first))[0]
    appointment = (
        await bo.post(
            f"/v1/accounts/{first}/appointments", {"slot_id": slot["id"], "reason": "x"}, _key()
        )
    ).json()
    response = await bo.post(
        f"/v1/accounts/{second}/appointments/{appointment['id']}/cancel", key=_key()
    )
    assert _error(response) == (404, "appointment_not_found")


def _neighbour(engine: Engine, like_account: str) -> uuid.UUID:
    """Another account in the same service area (sandboxes each have their own)."""
    account_id = uuid.uuid4()
    _execute(
        engine,
        "INSERT INTO accounts (id, customer_name, service_area_id, plan_id, status, scenario)"
        " SELECT :id, 'Neighbour', service_area_id, plan_id, 'active', scenario"
        " FROM accounts WHERE id = :like",
        id=account_id,
        like=like_account,
    )
    return account_id


def _book_directly(engine: Engine, account_id: uuid.UUID, slot_id: str, seat: int) -> None:
    _execute(
        engine,
        "INSERT INTO appointments (id, account_id, slot_id, seat_no, status, reason)"
        " VALUES (:id, :account, :slot, :seat, 'booked', 'test')",
        id=uuid.uuid4(),
        account=account_id,
        slot=slot_id,
        seat=seat,
    )
