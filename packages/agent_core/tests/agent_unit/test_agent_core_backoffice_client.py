"""BackofficeClient behaviour against stub transports: headers, error mapping, replays."""

import json
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from pydantic import SecretStr

from agent_core.backoffice import (
    BackofficeClient,
    BackofficeMisconfiguredError,
    BackofficeRejectedError,
    BackofficeUnavailableError,
    IssueCreditBody,
)

TOKEN = "agent-token-not-real-0123456789abcdef"
ACCOUNT = uuid.UUID("00000000-0000-4000-8000-000000000001")
INVOICE = uuid.UUID("00000000-0000-4000-8000-000000000002")

Handler = Callable[[httpx.Request], httpx.Response]

CREDIT = {
    "id": str(uuid.uuid4()),
    "invoice_id": str(INVOICE),
    "amount_cents": 500,
    "reason_code": "goodwill",
    "note": "",
    "created_at": "2026-11-09T12:00:00Z",
}


def _client(handler: Handler) -> BackofficeClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(handler), base_url="http://bo.test")
    return BackofficeClient(http, SecretStr(TOKEN))


def _error(status: int, code: str, message: str = "explained") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": message}})


def _credit_body() -> IssueCreditBody:
    return IssueCreditBody(amount_cents=500, invoice_id=INVOICE, reason_code="goodwill")


async def test_write_sends_token_key_and_body_and_reports_replays() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        replayed = {"Idempotent-Replayed": "true"} if len(seen) > 1 else {}
        return httpx.Response(201, json=CREDIT, headers=replayed)

    client = _client(handler)
    first = await client.issue_credit(ACCOUNT, _credit_body(), idempotency_key="key-1")
    second = await client.issue_credit(ACCOUNT, _credit_body(), idempotency_key="key-1")
    assert (first.replayed, second.replayed) == (False, True)
    assert first.value.amount_cents == 500
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == f"/v1/accounts/{ACCOUNT}/credits"
    assert request.headers["Authorization"] == f"Bearer {TOKEN}"
    assert request.headers["Idempotency-Key"] == "key-1"
    assert json.loads(request.content) == {
        "amount_cents": 500,
        "invoice_id": str(INVOICE),
        "reason_code": "goodwill",
        "note": "",
    }


async def test_reads_send_no_idempotency_key_and_pass_query_parameters() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=[])

    since = datetime(2026, 11, 1, tzinfo=UTC)
    device = uuid.uuid4()
    await _client(handler).connection_events(ACCOUNT, device, since)
    await _client(handler).appointment_slots(ACCOUNT, days=7)
    events, slots = seen
    assert "Idempotency-Key" not in events.headers
    assert events.url.path == f"/v1/accounts/{ACCOUNT}/devices/{device}/connection-events"
    assert events.url.params["since"] == since.isoformat()
    assert events.url.params["limit"] == "2000"
    assert slots.url.params["days"] == "7"


async def test_naive_since_is_refused_before_sending() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise AssertionError("must not be sent")

    with pytest.raises(ValueError, match="timezone-aware"):
        await _client(handler).connection_events(
            ACCOUNT, uuid.uuid4(), datetime.now(UTC).replace(tzinfo=None) - timedelta(days=1)
        )


async def test_business_rule_is_a_rejection_with_code_and_message() -> None:
    client = _client(lambda _: _error(422, "credit_exceeds_single_limit", "At most $50."))
    with pytest.raises(BackofficeRejectedError) as excinfo:
        await client.issue_credit(ACCOUNT, _credit_body(), idempotency_key="k")
    assert (excinfo.value.status, excinfo.value.code) == (422, "credit_exceeds_single_limit")
    assert excinfo.value.message == "At most $50."


@pytest.mark.parametrize(
    ("status", "code"),
    [(404, "invoice_not_found"), (409, "slot_full"), (422, "plan_change_cooldown")],
)
async def test_other_business_codes_are_rejections(status: int, code: str) -> None:
    with pytest.raises(BackofficeRejectedError):
        await _client(lambda _: _error(status, code)).credits(ACCOUNT)


@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(401, json={"error": {"code": "unauthorized", "message": "x"}}),
        httpx.Response(403, json={"error": {"code": "forbidden", "message": "x"}}),
        _error(404, "account_not_found"),
        _error(409, "idempotency_key_reused"),
        _error(400, "idempotency_key_missing"),
        _error(422, "validation_error"),
        httpx.Response(418, text="not json"),
        httpx.Response(200, json={"unexpected": True}),
        httpx.Response(200, json=[{"id": "not-a-uuid"}]),
    ],
)
async def test_our_own_mistakes_are_misconfiguration(response: httpx.Response) -> None:
    with pytest.raises(BackofficeMisconfiguredError):
        await _client(lambda _: response).account(ACCOUNT)


@pytest.mark.parametrize("status", [500, 502, 503, 504])
async def test_server_errors_are_unavailable(status: int) -> None:
    client = _client(lambda _: _error(status, "fault_injected"))
    with pytest.raises(BackofficeUnavailableError):
        await client.issue_credit(ACCOUNT, _credit_body(), idempotency_key="k")


@pytest.mark.parametrize(
    "exception",
    [httpx.ReadTimeout("slow"), httpx.ConnectError("refused"), httpx.RemoteProtocolError("x")],
)
async def test_transport_failures_are_unavailable(exception: Exception) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise exception

    with pytest.raises(BackofficeUnavailableError):
        await _client(handler).plans()


async def test_error_messages_never_contain_the_token() -> None:
    client = _client(lambda _: _error(403, "forbidden"))
    with pytest.raises(BackofficeMisconfiguredError) as excinfo:
        await client.plans()
    assert TOKEN not in str(excinfo.value)
    assert TOKEN not in repr(excinfo.value)
