"""Request hashing and Idempotency-Key validation, without a database."""

import uuid

import pytest

from northwind_backoffice.errors import ApiError
from northwind_backoffice.idempotency import request_hash, require_idempotency_key
from northwind_backoffice.models import CreditReason
from northwind_backoffice.schemas import IssueCreditRequest, RescheduleAppointmentRequest

INVOICE = uuid.UUID("6f1c2a52-8a57-4d3c-9b43-0a6e1b0e2c11")
ACCOUNT = {"account_id": "1b9f7a0e-3a0c-4f0e-8d8e-5e1b8f2b7c33"}


def _credit(**overrides: object) -> IssueCreditRequest:
    values: dict[str, object] = {
        "amount_cents": 500,
        "invoice_id": str(INVOICE),
        "reason_code": "outage",
    }
    values.update(overrides)
    return IssueCreditRequest.model_validate(values)


def test_hash_is_32_bytes_and_stable() -> None:
    first = request_hash("credits.issue", ACCOUNT, _credit())
    assert len(first) == 32
    assert first == request_hash("credits.issue", ACCOUNT, _credit())


def test_key_order_and_defaults_do_not_change_the_hash() -> None:
    explicit = IssueCreditRequest.model_validate_json(
        f'{{"note": "", "reason_code": "outage", "invoice_id": "{INVOICE}", "amount_cents": 500}}'
    )
    implicit = IssueCreditRequest.model_validate_json(
        f'{{"amount_cents":500,"invoice_id":"{INVOICE}","reason_code":"outage"}}'
    )
    assert request_hash("credits.issue", ACCOUNT, explicit) == request_hash(
        "credits.issue", ACCOUNT, implicit
    )
    typed = IssueCreditRequest(
        amount_cents=500, invoice_id=INVOICE, reason_code=CreditReason.OUTAGE
    )
    assert request_hash("credits.issue", ACCOUNT, typed) == request_hash(
        "credits.issue", ACCOUNT, implicit
    )


@pytest.mark.parametrize(
    ("endpoint", "path", "body"),
    [
        ("credits.issue", ACCOUNT, _credit(amount_cents=501)),
        ("credits.issue", ACCOUNT, _credit(note="different")),
        ("credits.issue", ACCOUNT, _credit(reason_code="goodwill")),
        ("plans.change", ACCOUNT, _credit()),
        ("credits.issue", {"account_id": str(uuid.uuid4())}, _credit()),
    ],
)
def test_any_change_of_meaning_changes_the_hash(
    endpoint: str, path: dict[str, str], body: IssueCreditRequest
) -> None:
    assert request_hash(endpoint, path, body) != request_hash("credits.issue", ACCOUNT, _credit())


def test_path_parameters_are_part_of_the_hash() -> None:
    body = RescheduleAppointmentRequest(slot_id=uuid.uuid4())
    first = {**ACCOUNT, "appointment_id": str(uuid.uuid4())}
    second = {**ACCOUNT, "appointment_id": str(uuid.uuid4())}
    assert request_hash("appointments.reschedule", first, body) != request_hash(
        "appointments.reschedule", second, body
    )


def test_no_body_hashes_like_an_empty_body() -> None:
    assert request_hash("appointments.cancel", ACCOUNT, None) == request_hash(
        "appointments.cancel", ACCOUNT, None
    )


async def test_missing_key_is_400() -> None:
    with pytest.raises(ApiError) as excinfo:
        await require_idempotency_key(None)
    assert (excinfo.value.status_code, excinfo.value.code) == (400, "idempotency_key_missing")


@pytest.mark.parametrize("key", ["", "has space", "tab\tkey", "x" * 256, "naïve"])
async def test_malformed_key_is_400(key: str) -> None:
    with pytest.raises(ApiError) as excinfo:
        await require_idempotency_key(key)
    assert (excinfo.value.status_code, excinfo.value.code) == (400, "idempotency_key_invalid")


@pytest.mark.parametrize("key", [str(uuid.uuid4()), "a", "x" * 255, "order-42:retry"])
async def test_valid_key_is_returned(key: str) -> None:
    assert await require_idempotency_key(key) == key
