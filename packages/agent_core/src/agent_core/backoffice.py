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

No automatic retries here: ADR 0002 forbids retrying a 4xx, and the M10 retry policy
for timeouts and 5xx belongs one layer up. Timeouts are configured on the
`httpx.AsyncClient` passed in, which is shared with the rest of the API process.
"""

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, SecretStr, TypeAdapter, ValidationError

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


class BackofficeClient:
    def __init__(self, http: httpx.AsyncClient, agent_token: SecretStr) -> None:
        self._http = http
        self._token = agent_token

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
        all_headers.update(headers or {})
        try:
            response = await self._http.request(
                route.method, path, params=params, json=json, headers=all_headers
            )
        except httpx.TimeoutException as exc:
            raise BackofficeUnavailableError(f"{name}: timed out") from exc
        except httpx.TransportError as exc:
            raise BackofficeUnavailableError(f"{name}: {type(exc).__name__}") from exc
        if response.status_code == route.success:
            return response
        raise _error_for(name, response)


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
