"""Retries, deadlines and the circuit breaker, on the backoffice client with stub transports.

The rule that matters most for safety: a 4xx business rejection is never retried
(ADR 0002), because the backoffice stores nothing for it and a retry would be
evaluated again.
"""

import asyncio
import time
import uuid
from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from agent_core import resilience
from agent_core.backoffice import (
    BackofficeClient,
    BackofficeRejectedError,
    BackofficeUnavailableError,
    IssueCreditBody,
)
from agent_core.resilience import BreakerState, CircuitBreaker, RetryPolicy
from northwind_observability.testing import Metrics

TOKEN = "agent-token-not-real-0123456789abcdef"
ACCOUNT = uuid.UUID("00000000-0000-4000-8000-000000000001")
INVOICE = uuid.UUID("00000000-0000-4000-8000-000000000002")
CREDIT = {
    "id": str(uuid.uuid4()),
    "invoice_id": str(INVOICE),
    "amount_cents": 500,
    "reason_code": "goodwill",
    "note": "",
    "created_at": "2026-11-09T12:00:00Z",
}
ACCOUNT_BODY = {
    "id": str(ACCOUNT),
    "customer_name": "Test Customer",
    "status": "active",
    "plan": {
        "id": "fiber-300",
        "name": "Fiber 300",
        "download_mbps": 300,
        "upload_mbps": 300,
        "monthly_price_cents": 4500,
    },
    "service_area": {"name": "North", "timezone": "Europe/Berlin"},
}
# Fast backoff, so the tests take milliseconds.
FAST = RetryPolicy(base_seconds=0.001, cap_seconds=0.002)

Responder = Callable[[httpx.Request], httpx.Response]


class Script:
    """A transport answering from a list, recording each request."""

    def __init__(self, *responses: httpx.Response | Exception) -> None:
        self.responses = list(responses)
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        item = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        if isinstance(item, Exception):
            raise item
        return item


def _client(
    script: Responder, *, retry: RetryPolicy = FAST, breaker: CircuitBreaker | None = None
) -> BackofficeClient:
    http = httpx.AsyncClient(transport=httpx.MockTransport(script), base_url="http://bo.test")
    return BackofficeClient(
        http, SecretStr(TOKEN), retry=retry, breaker=breaker or CircuitBreaker("backoffice-test")
    )


def _error(status: int, code: str = "server_error") -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": code, "message": "explained"}})


def _credit() -> IssueCreditBody:
    return IssueCreditBody(amount_cents=500, invoice_id=INVOICE, reason_code="goodwill")


# --- Retries --------------------------------------------------------------------------


async def test_a_transient_error_is_retried_with_the_same_idempotency_key(
    metrics: Metrics,
) -> None:
    script = Script(_error(503), httpx.Response(201, json=CREDIT))
    before = metrics.value("dependency.retries", dependency="backoffice", reason="5xx")

    written = await _client(script).issue_credit(ACCOUNT, _credit(), idempotency_key="k-1")

    assert written.value.amount_cents == 500
    assert [r.headers["Idempotency-Key"] for r in script.requests] == ["k-1", "k-1"]
    assert metrics.value("dependency.retries", dependency="backoffice", reason="5xx") == (
        before + 1
    )


@pytest.mark.parametrize(
    ("status", "code"),
    [
        (409, "slot_full"),
        (422, "credit_exceeds_single_limit"),
        (404, "invoice_not_found"),
        (400, "account_cancelled"),
    ],
)
async def test_a_business_rejection_is_never_retried(status: int, code: str) -> None:
    script = Script(_error(status, code), httpx.Response(201, json=CREDIT))

    with pytest.raises(BackofficeRejectedError):
        await _client(script).issue_credit(ACCOUNT, _credit(), idempotency_key="k-1")

    # One request: a retry could be evaluated again and succeed (ADR 0002).
    assert len(script.requests) == 1


async def test_a_500_is_not_retried() -> None:
    # An unexpected server error is more likely a bug than a passing condition.
    script = Script(_error(500), httpx.Response(200, json=ACCOUNT_BODY))

    with pytest.raises(BackofficeUnavailableError):
        await _client(script).account(ACCOUNT)

    assert len(script.requests) == 1


async def test_gives_up_after_three_attempts() -> None:
    script = Script(_error(503))

    with pytest.raises(BackofficeUnavailableError):
        await _client(script).account(ACCOUNT)

    assert len(script.requests) == 3


@pytest.mark.parametrize(
    "failure", [httpx.ConnectError("refused"), httpx.ReadTimeout("slow")], ids=["connect", "read"]
)
async def test_transport_failures_are_retried(failure: Exception) -> None:
    script = Script(failure, httpx.Response(200, json=ACCOUNT_BODY))

    account = await _client(script).account(ACCOUNT)

    assert account.id == ACCOUNT
    assert len(script.requests) == 2


async def test_retry_after_is_waited_for() -> None:
    busy = httpx.Response(
        503, json={"error": {"code": "busy", "message": "x"}}, headers={"Retry-After": "1"}
    )
    script = Script(busy, httpx.Response(200, json=ACCOUNT_BODY))
    started = time.monotonic()

    await _client(script).account(ACCOUNT)

    assert time.monotonic() - started >= 1.0
    assert len(script.requests) == 2


async def test_a_429_is_retried_only_with_retry_after() -> None:
    without = Script(_error(429, "too_many_requests"), httpx.Response(200, json=ACCOUNT_BODY))
    with pytest.raises(BackofficeRejectedError):
        await _client(without).account(ACCOUNT)
    assert len(without.requests) == 1

    told = httpx.Response(
        429, json={"error": {"code": "slow_down", "message": "x"}}, headers={"Retry-After": "0"}
    )
    with_header = Script(told, httpx.Response(200, json=ACCOUNT_BODY))
    await _client(with_header).account(ACCOUNT)
    assert len(with_header.requests) == 2


async def test_no_retry_starts_that_would_pass_the_deadline() -> None:
    busy = httpx.Response(
        503, json={"error": {"code": "busy", "message": "x"}}, headers={"Retry-After": "5"}
    )
    script = Script(busy, httpx.Response(200, json=ACCOUNT_BODY))

    with resilience.deadline_after(3.0), pytest.raises(BackofficeUnavailableError):
        await _client(script).account(ACCOUNT)

    assert len(script.requests) == 1


def test_parse_retry_after() -> None:
    assert resilience.parse_retry_after("3") == 3.0
    assert resilience.parse_retry_after(None) is None
    assert resilience.parse_retry_after("soon") is None
    assert resilience.parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT") == 0.0


def test_full_jitter_stays_under_the_cap() -> None:
    policy = RetryPolicy(base_seconds=0.2, cap_seconds=2.0, max_attempts=10)
    for attempt in range(1, 10):
        delay = policy.delay(attempt, None)
        assert delay is not None
        assert 0 <= delay <= min(2.0, 0.2 * 2 ** (attempt - 1))
    assert policy.delay(10, None) is None


# --- Deadlines ------------------------------------------------------------------------


async def test_a_hung_call_ends_at_the_deadline() -> None:
    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, json=ACCOUNT_BODY)

    http = httpx.AsyncClient(transport=httpx.MockTransport(hang), base_url="http://bo.test")
    client = BackofficeClient(
        http, SecretStr(TOKEN), retry=FAST, breaker=CircuitBreaker("backoffice-test")
    )
    started = time.monotonic()

    with resilience.deadline_after(2.5), pytest.raises(BackofficeUnavailableError):
        await client.account(ACCOUNT)

    # The first attempt gets the 1.5 s left after the margin; no time remains for more.
    assert time.monotonic() - started < 2.5


def test_call_timeout_is_the_smaller_of_its_own_and_the_turns() -> None:
    assert resilience.call_timeout(10.0) == 10.0
    with resilience.deadline_after(4.0):
        assert 2.5 < resilience.call_timeout(10.0) <= 3.0
        assert resilience.call_timeout(1.0) == 1.0
    with resilience.deadline_after(0.5), pytest.raises(resilience.DeadlineExceededError):
        resilience.call_timeout(10.0)


# --- Circuit breaker ------------------------------------------------------------------


async def test_the_breaker_opens_after_five_failures_and_fails_fast(metrics: Metrics) -> None:
    breaker = CircuitBreaker("backoffice-test", open_seconds=60)
    script = Script(_error(503))
    client = _client(script, retry=resilience.NO_RETRIES, breaker=breaker)
    for _ in range(5):
        with pytest.raises(BackofficeUnavailableError):
            await client.account(ACCOUNT)
    assert breaker.state is BreakerState.OPEN
    before = metrics.value("circuit_breaker.rejections", dependency="backoffice-test")

    with pytest.raises(BackofficeUnavailableError, match="circuit open"):
        await client.account(ACCOUNT)

    assert len(script.requests) == 5
    assert metrics.value("circuit_breaker.rejections", dependency="backoffice-test") == before + 1


async def test_rejections_never_open_the_breaker() -> None:
    breaker = CircuitBreaker("backoffice-test")
    client = _client(Script(_error(422, "credit_exceeds_single_limit")), breaker=breaker)
    for _ in range(10):
        with pytest.raises(BackofficeRejectedError):
            await client.issue_credit(ACCOUNT, _credit(), idempotency_key="k")
    assert breaker.state is BreakerState.CLOSED


def _state(breaker: CircuitBreaker) -> BreakerState:
    # A function call, so the type checker does not keep the state from a line before.
    return breaker.state


async def test_after_the_cool_down_one_probe_decides() -> None:
    breaker = CircuitBreaker("backoffice-test", failure_threshold=1, open_seconds=0.05)
    breaker.record_failure()
    assert _state(breaker) is BreakerState.OPEN
    await asyncio.sleep(0.06)
    assert _state(breaker) is BreakerState.HALF_OPEN

    breaker.before_call()  # the probe
    with pytest.raises(resilience.CircuitOpenError):
        breaker.before_call()  # everyone else waits for it
    breaker.record_failure()
    assert _state(breaker) is BreakerState.OPEN

    await asyncio.sleep(0.06)
    breaker.before_call()
    breaker.record_success()
    assert _state(breaker) is BreakerState.CLOSED
