"""Typed async client for the backoffice's agent-scope routes (ADR 0002).

The client is generic: every method takes the account ID explicitly. It never decides
which account to use. The agent's tools (tools.py) pass the account from the
authenticated session, never from model output.

Each route is declared once in ROUTES, with its method, path, success status and the
models the client reads and sends. A contract test compares these declarations with
the committed `services/backoffice/openapi.json`, so the client and the service cannot
drift apart silently.

Error mapping, chosen so the agent can tell the customer something true:

- `BackofficeRejectedError`: a business rule said no (for example a credit above the
  backoffice's hard limit, a full slot, or an unknown invoice). Nothing happened; the
  model can explain the reason.
- `BackofficeUnavailableError`: timeout, connection failure or 5xx. The outcome of a write
  is unknown; retrying with the same idempotency key is safe.
- `BackofficeMisconfiguredError`: our bug, not the customer's: a rejected token, an unknown
  account (the session's account must exist), a malformed request or response, or an
  idempotency key reused for a different request.

Retries (milestone D, agent_core.resilience): this client is the one layer that
retries backoffice calls. Timeouts, connection errors and 502/503/504 are retried up to
twice, with backoff or the server's Retry-After; writes are resent with the same
Idempotency-Key, so a write that had committed is replayed, not repeated. A 4xx is
never retried (ADR 0002): a rejection is stored nowhere, so a retry would be evaluated
again. Each call's timeout is the smaller of the client's and the turn's time left, and
a circuit breaker fails calls at once while the backoffice is down.
"""

import asyncio
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

from agent_core.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    DeadlineExceededError,
    RetryPolicy,
    RetryReason,
    call_timeout,
    parse_retry_after,
    record_retry,
)

# --- Response models: only the fields the agent reads. ---------------------------------
# extra="ignore": the backoffice may add response fields without breaking the client.


class _Response(BaseModel):
    model_config = ConfigDict(extra="ignore", frozen=True)


class Plan(_Response):
    id: str
    name: str
    download_mbps: int
    upload_mbps: int
    monthly_price_cents: int


class ServiceArea(_Response):
    name: str
    timezone: str


class Account(_Response):
    id: uuid.UUID
    customer_name: str
    status: Literal["active", "suspended", "cancelled"]
    plan: Plan
    service_area: ServiceArea


class Device(_Response):
    id: uuid.UUID
    model: str
    serial_number: str
    installed_at: datetime


class ConnectionEvent(_Response):
    occurred_at: datetime
    kind: Literal["connected", "disconnected"]


class Outage(_Response):
    id: uuid.UUID
    summary: str
    status: Literal["investigating", "identified", "resolved"]
    started_at: datetime
    ended_at: datetime | None


class Slot(_Response):
    id: uuid.UUID
    starts_at: datetime
    ends_at: datetime


class Appointment(_Response):
    id: uuid.UUID
    status: Literal["booked", "cancelled", "completed"]
    reason: str
    starts_at: datetime
    ends_at: datetime


class InvoiceLine(_Response):
    kind: Literal["recurring", "one_off"]
    description: str
    amount_cents: int


class Invoice(_Response):
    id: uuid.UUID
    period_start: date
    period_end: date
    due_on: date
    status: Literal["open", "paid"]
    total_cents: int
    lines: list[InvoiceLine]


CreditReason = Literal["outage", "service_issue", "billing_error", "goodwill"]


class Credit(_Response):
    id: uuid.UUID
    # None: the current billing period, not invoiced yet.
    invoice_id: uuid.UUID | None
    amount_cents: int
    reason_code: CreditReason
    note: str
    created_at: datetime


class PlanChange(_Response):
    id: uuid.UUID
    from_plan_id: str
    to_plan_id: str
    effective_on: date


# --- Request bodies. ------------------------------------------------------------------


class _Request(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class BookAppointmentBody(_Request):
    slot_id: uuid.UUID
    reason: str = Field(min_length=1, max_length=500)


class RescheduleAppointmentBody(_Request):
    slot_id: uuid.UUID


class IssueCreditBody(_Request):
    amount_cents: int = Field(gt=0, strict=True)
    invoice_id: uuid.UUID | None = None
    reason_code: CreditReason
    note: str = Field(default="", max_length=500)


class ChangePlanBody(_Request):
    to_plan_id: str = Field(min_length=1, max_length=64)


# --- Route declarations (checked against openapi.json by the contract test). ----------


@dataclass(frozen=True)
class Route:
    method: Literal["GET", "POST"]
    path: str
    success: int
    response: type[_Response]
    many: bool = False
    request: type[_Request] | None = None
    query: tuple[str, ...] = ()
    write: bool = False


_ACCOUNT = "/v1/accounts/{account_id}"

ROUTES: dict[str, Route] = {
    "plans.list": Route("GET", "/v1/plans", 200, Plan, many=True),
    "accounts.get": Route("GET", _ACCOUNT, 200, Account),
    "devices.list": Route("GET", f"{_ACCOUNT}/devices", 200, Device, many=True),
    "devices.events": Route(
        "GET",
        f"{_ACCOUNT}/devices/{{device_id}}/connection-events",
        200,
        ConnectionEvent,
        many=True,
        query=("since", "limit"),
    ),
    "outages.list": Route("GET", f"{_ACCOUNT}/outages", 200, Outage, many=True),
    "appointments.slots": Route(
        "GET", f"{_ACCOUNT}/appointment-slots", 200, Slot, many=True, query=("days",)
    ),
    "appointments.list": Route("GET", f"{_ACCOUNT}/appointments", 200, Appointment, many=True),
    "invoices.list": Route("GET", f"{_ACCOUNT}/invoices", 200, Invoice, many=True),
    "credits.list": Route("GET", f"{_ACCOUNT}/credits", 200, Credit, many=True),
    "appointments.book": Route(
        "POST",
        f"{_ACCOUNT}/appointments",
        201,
        Appointment,
        request=BookAppointmentBody,
        write=True,
    ),
    "appointments.reschedule": Route(
        "POST",
        f"{_ACCOUNT}/appointments/{{appointment_id}}/reschedule",
        200,
        Appointment,
        request=RescheduleAppointmentBody,
        write=True,
    ),
    "appointments.cancel": Route(
        "POST",
        f"{_ACCOUNT}/appointments/{{appointment_id}}/cancel",
        200,
        Appointment,
        write=True,
    ),
    "credits.issue": Route(
        "POST", f"{_ACCOUNT}/credits", 201, Credit, request=IssueCreditBody, write=True
    ),
    "plans.change": Route(
        "POST", f"{_ACCOUNT}/plan-changes", 201, PlanChange, request=ChangePlanBody, write=True
    ),
}

# The longest window the backoffice serves, and the most events it returns per call.
MAX_EVENT_DAYS = 30
MAX_EVENTS = 2000


# --- Errors. --------------------------------------------------------------------------


class BackofficeError(Exception):
    """Base class. Messages never contain tokens, URLs with secrets, or request bodies."""


class BackofficeRejectedError(BackofficeError):
    """A business rule refused the request; nothing was changed."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"{status} {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class BackofficeUnavailableError(BackofficeError):
    """Timeout, connection failure or server error; a write's outcome is unknown."""


class BackofficeMisconfiguredError(BackofficeError):
    """A bug on our side: bad token, unknown account, malformed request or response."""


# Codes that mean our request was wrong, not that the customer's request was refused.
_OUR_BUG_CODES = frozenset(
    {
        "account_not_found",
        "idempotency_key_missing",
        "idempotency_key_invalid",
        "idempotency_key_reused",
        "validation_error",
    }
)

_REPLAYED_HEADER = "Idempotent-Replayed"


@dataclass(frozen=True)
class Written[T]:
    """A write's result. `replayed` is true when the backoffice returned the stored
    response for an idempotency key it had already seen, so nothing happened twice."""

    value: T
    replayed: bool


# Retried: the backoffice may answer the same request differently a moment later.
_TRANSIENT_STATUSES = frozenset({502, 503, 504})
# A connect timeout longer than this means the service is not there.
_CONNECT_TIMEOUT_SECONDS = 2.0


class BackofficeClient:
    def __init__(
        self,
        http: httpx.AsyncClient,
        agent_token: SecretStr,
        *,
        retry: RetryPolicy | None = None,
        breaker: CircuitBreaker | None = None,
        timeout_seconds: float | None = None,
    ) -> None:
        self._http = http
        self._token = agent_token
        self._retry = retry or RetryPolicy()
        self._breaker = breaker or CircuitBreaker("backoffice")
        # Per call, before the deadline shortens it; defaults to the client's read timeout.
        self._timeout = timeout_seconds or http.timeout.read or 10.0

    @property
    def breaker(self) -> CircuitBreaker:
        return self._breaker

    # --- Reads ---

    async def plans(self) -> list[Plan]:
        return await self._get_many("plans.list", Plan, {})

    async def account(self, account_id: uuid.UUID) -> Account:
        return _parse(Account, await self._send("accounts.get", {"account_id": account_id}))

    async def devices(self, account_id: uuid.UUID) -> list[Device]:
        return await self._get_many("devices.list", Device, {"account_id": account_id})

    async def connection_events(
        self, account_id: uuid.UUID, device_id: uuid.UUID, since: datetime
    ) -> list[ConnectionEvent]:
        if since.tzinfo is None:
            # The backoffice rejects naive times (422); catching it here keeps the
            # mistake ours and visible in tests.
            raise ValueError("since must be timezone-aware")
        return await self._get_many(
            "devices.events",
            ConnectionEvent,
            {"account_id": account_id, "device_id": device_id},
            params={"since": since.isoformat(), "limit": MAX_EVENTS},
        )

    async def outages(self, account_id: uuid.UUID) -> list[Outage]:
        return await self._get_many("outages.list", Outage, {"account_id": account_id})

    async def appointment_slots(self, account_id: uuid.UUID, days: int) -> list[Slot]:
        return await self._get_many(
            "appointments.slots", Slot, {"account_id": account_id}, params={"days": days}
        )

    async def appointments(self, account_id: uuid.UUID) -> list[Appointment]:
        return await self._get_many("appointments.list", Appointment, {"account_id": account_id})

    async def invoices(self, account_id: uuid.UUID) -> list[Invoice]:
        return await self._get_many("invoices.list", Invoice, {"account_id": account_id})

    async def credits(self, account_id: uuid.UUID) -> list[Credit]:
        return await self._get_many("credits.list", Credit, {"account_id": account_id})

    # --- Writes: each needs an idempotency key, derived by the caller (never random
    # at execution time; see agent_core.tools). ---

    async def book_appointment(
        self, account_id: uuid.UUID, body: BookAppointmentBody, *, idempotency_key: str
    ) -> Written[Appointment]:
        return await self._write(
            "appointments.book", Appointment, {"account_id": account_id}, body, idempotency_key
        )

    async def reschedule_appointment(
        self,
        account_id: uuid.UUID,
        appointment_id: uuid.UUID,
        body: RescheduleAppointmentBody,
        *,
        idempotency_key: str,
    ) -> Written[Appointment]:
        ids = {"account_id": account_id, "appointment_id": appointment_id}
        return await self._write("appointments.reschedule", Appointment, ids, body, idempotency_key)

    async def cancel_appointment(
        self, account_id: uuid.UUID, appointment_id: uuid.UUID, *, idempotency_key: str
    ) -> Written[Appointment]:
        ids = {"account_id": account_id, "appointment_id": appointment_id}
        return await self._write("appointments.cancel", Appointment, ids, None, idempotency_key)

    async def issue_credit(
        self, account_id: uuid.UUID, body: IssueCreditBody, *, idempotency_key: str
    ) -> Written[Credit]:
        return await self._write(
            "credits.issue", Credit, {"account_id": account_id}, body, idempotency_key
        )

    async def change_plan(
        self, account_id: uuid.UUID, body: ChangePlanBody, *, idempotency_key: str
    ) -> Written[PlanChange]:
        return await self._write(
            "plans.change", PlanChange, {"account_id": account_id}, body, idempotency_key
        )

    # --- Plumbing ---

    async def _get_many[R: _Response](
        self,
        name: str,
        model: type[R],
        ids: Mapping[str, uuid.UUID],
        *,
        params: dict[str, Any] | None = None,
    ) -> list[R]:
        return _parse_list(model, await self._send(name, ids, params=params))

    async def _write[R: _Response](
        self,
        name: str,
        model: type[R],
        ids: Mapping[str, uuid.UUID],
        body: _Request | None,
        idempotency_key: str,
    ) -> Written[R]:
        response = await self._send(
            name,
            ids,
            json=body.model_dump(mode="json") if body is not None else None,
            headers={"Idempotency-Key": idempotency_key},
        )
        replayed = response.headers.get(_REPLAYED_HEADER, "").lower() == "true"
        return Written(value=_parse(model, response), replayed=replayed)

    async def _send(
        self,
        name: str,
        ids: Mapping[str, uuid.UUID],
        *,
        params: dict[str, Any] | None = None,
        json: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> httpx.Response:
        route = ROUTES[name]
        path = route.path.format(**{key: str(value) for key, value in ids.items()})
        all_headers = {"Authorization": f"Bearer {self._token.get_secret_value()}"}
        # The same headers on every attempt: a retried write carries the same key.
        all_headers.update(headers or {})
        attempt = 0
        while True:
            attempt += 1
            try:
                self._breaker.before_call()
                timeout = call_timeout(self._timeout)
            except CircuitOpenError as exc:
                raise BackofficeUnavailableError(f"{name}: circuit open") from exc
            except DeadlineExceededError as exc:
                raise BackofficeUnavailableError(f"{name}: no time left in the turn") from exc
            reason: RetryReason
            retry_after: float | None = None
            try:
                # httpx timeouts apply per phase (connect, each read); asyncio.timeout
                # bounds the whole attempt, so a slow trickle cannot outlive the turn.
                async with asyncio.timeout(timeout):
                    response = await self._http.request(
                        route.method,
                        path,
                        params=params,
                        json=json,
                        headers=all_headers,
                        timeout=httpx.Timeout(
                            timeout, connect=min(_CONNECT_TIMEOUT_SECONDS, timeout)
                        ),
                    )
            except (httpx.TimeoutException, TimeoutError):
                reason, failure = "timeout", f"{name}: timed out"
            except httpx.TransportError as exc:
                reason, failure = "connect", f"{name}: {type(exc).__name__}"
            except BaseException:
                self._breaker.release_probe()
                raise
            else:
                status = response.status_code
                if status == route.success:
                    self._breaker.record_success()
                    return response
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                if status in _TRANSIENT_STATUSES or (status == 429 and retry_after is not None):
                    reason = "retry_after" if retry_after is not None else "5xx"
                    failure = f"{name}: {status}"
                else:
                    # An answer, not a failure of the service: the breaker stays closed,
                    # and a 4xx is never retried.
                    if status < 500:
                        self._breaker.record_success()
                    else:
                        self._breaker.record_failure()
                    raise _error_for(name, response)
            self._breaker.record_failure()
            delay = self._retry.delay(attempt, retry_after)
            if delay is None:
                raise BackofficeUnavailableError(failure)
            record_retry("backoffice", reason)
            await asyncio.sleep(delay)


def _error_for(name: str, response: httpx.Response) -> BackofficeError:
    status = response.status_code
    if status >= 500:
        return BackofficeUnavailableError(f"{name}: {status}")
    if status in (401, 403):
        return BackofficeMisconfiguredError(f"{name}: {status}, check BACKOFFICE_AGENT_TOKEN")
    try:
        error = _ERROR.validate_json(response.content).error
    except ValidationError:
        return BackofficeMisconfiguredError(f"{name}: {status} without an error body")
    if error.code in _OUR_BUG_CODES:
        return BackofficeMisconfiguredError(f"{name}: {status} {error.code}")
    if 400 <= status < 500:
        return BackofficeRejectedError(status, error.code, error.message)
    return BackofficeMisconfiguredError(f"{name}: unexpected status {status}")


class _ErrorBody(BaseModel):
    code: str
    message: str


class _ErrorEnvelope(BaseModel):
    error: _ErrorBody


_ERROR = TypeAdapter(_ErrorEnvelope)


def _parse[R: _Response](model: type[R], response: httpx.Response) -> R:
    try:
        return model.model_validate_json(response.content)
    except ValidationError as exc:
        raise BackofficeMisconfiguredError(f"unexpected {model.__name__} response") from exc


def _parse_list[R: _Response](model: type[R], response: httpx.Response) -> list[R]:
    try:
        items = _RAW_LIST.validate_json(response.content)
        return [model.model_validate(item) for item in items]
    except ValidationError as exc:
        raise BackofficeMisconfiguredError(f"unexpected {model.__name__} list response") from exc


_RAW_LIST = TypeAdapter(list[dict[str, Any]])
