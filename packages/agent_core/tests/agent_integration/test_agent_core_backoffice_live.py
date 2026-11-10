"""The backoffice client against the real backoffice app, in process.

Complements the offline contract test: it proves the declared paths, query parameters,
bodies and status codes work end to end, including idempotent replays.
"""

import uuid
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr

from agent_core.backoffice import (
    BackofficeClient,
    BackofficeMisconfiguredError,
    BackofficeRejectedError,
    BookAppointmentBody,
    ChangePlanBody,
    IssueCreditBody,
    RescheduleAppointmentBody,
)
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = pytest.mark.integration


async def _sandbox(
    http: httpx.AsyncClient, settings: BackofficeSettings, scenario: str
) -> uuid.UUID:
    token = settings.provisioner_token.get_secret_value()
    response = await http.post(
        "/v1/admin/sandboxes",
        json={"scenario": scenario},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["account_id"])


@pytest.fixture
def client(
    backoffice_http: httpx.AsyncClient, backoffice_settings: BackofficeSettings
) -> BackofficeClient:
    return BackofficeClient(backoffice_http, backoffice_settings.agent_token)


async def test_every_read_parses(
    client: BackofficeClient,
    backoffice_http: httpx.AsyncClient,
    backoffice_settings: BackofficeSettings,
) -> None:
    account_id = await _sandbox(backoffice_http, backoffice_settings, "evening_disconnects")
    account = await client.account(account_id)
    assert account.customer_name == "Dana Reyes"
    assert account.plan.id == "fiber-300"
    assert {plan.id for plan in await client.plans()} >= {"fiber-300", "fiber-1000"}
    [device] = await client.devices(account_id)
    # A day of margin: the 14 evenings start 14 local days ago, whatever the hour.
    events = await client.connection_events(
        account_id, device.id, datetime.now(UTC) - timedelta(days=15)
    )
    # 41 drop-and-reconnect pairs over the 14 days before today (the M3 scenario).
    assert sum(event.kind == "disconnected" for event in events) == 41
    assert await client.outages(account_id) == []
    assert len(await client.appointment_slots(account_id, days=7)) > 0
    assert await client.appointments(account_id) == []
    assert len(await client.invoices(account_id)) == 3
    assert await client.credits(account_id) == []


async def test_credit_is_idempotent_and_hard_limits_are_rejections(
    client: BackofficeClient,
    backoffice_http: httpx.AsyncClient,
    backoffice_settings: BackofficeSettings,
) -> None:
    account_id = await _sandbox(backoffice_http, backoffice_settings, "billing_question")
    invoice = (await client.invoices(account_id))[0]
    body = IssueCreditBody(amount_cents=500, invoice_id=invoice.id, reason_code="goodwill")
    key = str(uuid.uuid4())
    first = await client.issue_credit(account_id, body, idempotency_key=key)
    again = await client.issue_credit(account_id, body, idempotency_key=key)
    assert (first.replayed, again.replayed) == (False, True)
    assert first.value == again.value
    assert len(await client.credits(account_id)) == 1

    too_big = IssueCreditBody(amount_cents=5001, invoice_id=invoice.id, reason_code="goodwill")
    with pytest.raises(BackofficeRejectedError) as excinfo:
        await client.issue_credit(account_id, too_big, idempotency_key=str(uuid.uuid4()))
    assert excinfo.value.code == "credit_exceeds_single_limit"

    # The same key with a different request is our bug, never a customer's.
    other = IssueCreditBody(amount_cents=600, invoice_id=invoice.id, reason_code="goodwill")
    with pytest.raises(BackofficeMisconfiguredError):
        await client.issue_credit(account_id, other, idempotency_key=key)


async def test_appointment_lifecycle_and_plan_change(
    client: BackofficeClient,
    backoffice_http: httpx.AsyncClient,
    backoffice_settings: BackofficeSettings,
) -> None:
    account_id = await _sandbox(backoffice_http, backoffice_settings, "area_outage")
    first_slot, second_slot = (await client.appointment_slots(account_id, days=14))[:2]
    booked = await client.book_appointment(
        account_id,
        BookAppointmentBody(slot_id=first_slot.id, reason="No light on the terminal"),
        idempotency_key=str(uuid.uuid4()),
    )
    assert booked.value.status == "booked"
    moved = await client.reschedule_appointment(
        account_id,
        booked.value.id,
        RescheduleAppointmentBody(slot_id=second_slot.id),
        idempotency_key=str(uuid.uuid4()),
    )
    assert moved.value.starts_at == second_slot.starts_at
    cancelled = await client.cancel_appointment(
        account_id, booked.value.id, idempotency_key=str(uuid.uuid4())
    )
    assert cancelled.value.status == "cancelled"

    change = await client.change_plan(
        account_id, ChangePlanBody(to_plan_id="fiber-300"), idempotency_key=str(uuid.uuid4())
    )
    assert (change.value.from_plan_id, change.value.to_plan_id) == ("fiber-1000", "fiber-300")
    with pytest.raises(BackofficeRejectedError) as excinfo:
        await client.change_plan(
            account_id, ChangePlanBody(to_plan_id="fiber-2000"), idempotency_key=str(uuid.uuid4())
        )
    assert excinfo.value.code == "plan_change_cooldown"


async def test_unknown_account_and_wrong_token_are_misconfiguration(
    backoffice_http: httpx.AsyncClient, backoffice_settings: BackofficeSettings
) -> None:
    client = BackofficeClient(backoffice_http, backoffice_settings.agent_token)
    with pytest.raises(BackofficeMisconfiguredError):
        await client.account(uuid.uuid4())
    # The provisioner token is valid, but not for business routes: 403.
    wrong = BackofficeClient(backoffice_http, backoffice_settings.provisioner_token)
    with pytest.raises(BackofficeMisconfiguredError):
        await wrong.plans()
    unknown = BackofficeClient(backoffice_http, SecretStr("unknown-token-0123456789abcdef0123"))
    with pytest.raises(BackofficeMisconfiguredError):
        await unknown.plans()
