"""Backoffice sandbox provisioning for demo sessions (provisioner scope, ADR 0002).

Every demo session gets its own sandbox account, created from a scenario template.
The provisioner token can list scenarios and create or delete sandboxes, nothing
else. Requests are not retried: a retried creation would only leave a spare sandbox,
but failing fast gives the customer a clear 503 instead of a long wait.
"""

import logging
import secrets
import uuid
from datetime import datetime

import httpx
from pydantic import BaseModel, SecretStr, TypeAdapter, ValidationError

logger = logging.getLogger(__name__)


class BackofficeUnavailableError(Exception):
    """The backoffice could not be reached, timed out, or answered unexpectedly."""


class UnknownScenarioError(Exception):
    def __init__(self, scenario: str, known: list[str]) -> None:
        super().__init__(scenario)
        self.known = known


class _Scenario(BaseModel):
    name: str
    random_choice: bool


class _Sandbox(BaseModel):
    account_id: uuid.UUID
    scenario: str


_SCENARIOS = TypeAdapter(list[_Scenario])
_SANDBOXES = TypeAdapter(list[_Sandbox])


class SandboxProvisioner:
    def __init__(self, http: httpx.AsyncClient, token: SecretStr) -> None:
        self._http = http
        self._token = token

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._token.get_secret_value()}"}

    async def _request(
        self, method: str, path: str, json: dict[str, str] | None = None
    ) -> httpx.Response:
        try:
            response = await self._http.request(method, path, headers=self._headers(), json=json)
        except httpx.HTTPError as exc:
            # The exception type only: messages can contain URLs and are not needed.
            logger.warning("backoffice %s %s failed: %s", method, path, type(exc).__name__)
            raise BackofficeUnavailableError from exc
        return response

    async def scenarios(self) -> list[_Scenario]:
        response = await self._request("GET", "/v1/admin/scenarios")
        if response.status_code != 200:
            # 401/403 here means a misconfigured token: an operator problem, but the
            # customer can only be told the demo is unavailable.
            logger.error("backoffice scenario list returned %s", response.status_code)
            raise BackofficeUnavailableError
        try:
            return _SCENARIOS.validate_json(response.content)
        except ValidationError as exc:
            logger.error("backoffice scenario list has an unexpected shape")
            raise BackofficeUnavailableError from exc

    async def choose(self, requested: str | None) -> str:
        """The requested scenario if the backoffice knows it, else a random one of
        those it offers at random (never an evaluation-only scenario)."""
        listed = await self.scenarios()
        known = [s.name for s in listed]
        offered = [s.name for s in listed if s.random_choice]
        if not offered:
            logger.error("backoffice lists no scenarios")
            raise BackofficeUnavailableError
        if requested is None:
            return secrets.choice(offered)
        if requested not in known:
            raise UnknownScenarioError(requested, known)
        return requested

    async def provision(self, scenario: str) -> uuid.UUID:
        response = await self._request("POST", "/v1/admin/sandboxes", json={"scenario": scenario})
        if response.status_code != 201:
            logger.error("backoffice sandbox creation returned %s", response.status_code)
            raise BackofficeUnavailableError
        try:
            return _Sandbox.model_validate_json(response.content).account_id
        except ValidationError as exc:
            logger.error("backoffice sandbox response has an unexpected shape")
            raise BackofficeUnavailableError from exc

    async def remove(self, account_id: uuid.UUID) -> None:
        """Deletes the sandbox; one already gone counts as deleted. Raises
        BackofficeUnavailableError otherwise, so the cleanup job tries again later."""
        response = await self._request("DELETE", f"/v1/admin/sandboxes/{account_id}")
        if response.status_code not in (204, 404):
            logger.error("deleting sandbox %s returned %s", account_id, response.status_code)
            raise BackofficeUnavailableError

    async def created_before(self, moment: datetime) -> list[uuid.UUID]:
        """Sandboxes created before `moment`, oldest first (up to 500 per call)."""
        response = await self._http.request(
            "GET",
            "/v1/admin/sandboxes",
            params={"created_before": moment.isoformat()},
            headers=self._headers(),
        )
        if response.status_code != 200:
            logger.error("backoffice sandbox list returned %s", response.status_code)
            raise BackofficeUnavailableError
        try:
            return [item.account_id for item in _SANDBOXES.validate_json(response.content)]
        except ValidationError as exc:
            logger.error("backoffice sandbox list has an unexpected shape")
            raise BackofficeUnavailableError from exc

    async def delete(self, account_id: uuid.UUID) -> None:
        """Best effort, for cleanup after a failed session creation; never raises.
        A sandbox left behind is collected by the worker's orphaned-sandbox job."""
        try:
            response = await self._request("DELETE", f"/v1/admin/sandboxes/{account_id}")
        except BackofficeUnavailableError:
            logger.warning("could not delete sandbox %s; left for cleanup", account_id)
            return
        if response.status_code not in (204, 404):
            logger.warning("deleting sandbox %s returned %s", account_id, response.status_code)
