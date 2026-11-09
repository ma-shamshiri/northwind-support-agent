"""Demo sessions provision a backoffice sandbox (decision 29).

The backoffice is the real app, in process, on its own test database. Failure cases
use stub transports instead, so they need no fault-injection setup.
"""

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx
import pytest
from sqlalchemy import Engine, text
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api import sessions
from northwind_api.config import Settings
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = pytest.mark.integration

# conftest.ClientFactory called with a transport; test modules cannot import conftest.
ClientFactory = Callable[
    [Settings, httpx.AsyncBaseTransport], AbstractAsyncContextManager[httpx.AsyncClient]
]
Handler = Callable[[httpx.Request], httpx.Response]


def _user_count(engine: Engine) -> int:
    with engine.connect() as conn:
        return int(conn.execute(text("SELECT count(*) FROM users")).scalar_one())


async def _backoffice_account(
    transport: httpx.AsyncBaseTransport, settings: BackofficeSettings, account_id: str
) -> httpx.Response:
    async with httpx.AsyncClient(transport=transport, base_url="http://backoffice.test") as bo:
        return await bo.get(
            f"/v1/accounts/{account_id}",
            headers={"Authorization": f"Bearer {settings.agent_token.get_secret_value()}"},
        )


async def test_named_scenario_gets_its_own_sandbox(
    client: httpx.AsyncClient,
    db_engine: Engine,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
) -> None:
    created = await client.post("/v1/sessions/demo", json={"scenario": "evening_disconnects"})
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["user"]["scenario"] == "evening_disconnects"
    with db_engine.connect() as conn:
        account_id, scenario = conn.execute(
            text("SELECT backoffice_account_id, sandbox_scenario FROM users WHERE id = :id"),
            {"id": body["user"]["id"]},
        ).one()
    assert scenario == "evening_disconnects"
    account = await _backoffice_account(backoffice_transport, backoffice_settings, account_id)
    assert account.status_code == 200
    # The account ID is server-side state: never returned to the customer.
    assert str(account_id) not in created.text

    me = await client.get("/v1/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert me.json()["scenario"] == "evening_disconnects"


async def test_sessions_get_separate_sandboxes_and_a_known_random_scenario(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    for _ in range(3):
        assert (await client.post("/v1/sessions/demo")).status_code == 201
    with db_engine.connect() as conn:
        rows = conn.execute(text("SELECT backoffice_account_id, sandbox_scenario FROM users")).all()
    assert len({account for account, _ in rows}) == 3
    known = {"area_outage", "evening_disconnects", "near_credit_limit", "billing_question"}
    assert {scenario for _, scenario in rows} <= known


async def test_unknown_scenario_is_rejected_before_anything_is_created(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    response = await client.post("/v1/sessions/demo", json={"scenario": "tv_bundles"})
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "unknown_scenario"
    assert "evening_disconnects" in error["message"]
    assert _user_count(db_engine) == 0


@pytest.mark.parametrize("body", [{"scenario": ""}, {"scenario": "x", "account_id": "a"}])
async def test_invalid_body_is_a_validation_error(
    client: httpx.AsyncClient, body: dict[str, str]
) -> None:
    response = await client.post("/v1/sessions/demo", json=body)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("connection refused", request=request)


def _forbidden(request: httpx.Request) -> httpx.Response:
    # What a wrong provisioner token produces.
    return httpx.Response(403, json={"error": {"code": "forbidden", "message": "no"}})


def _creation_fails(request: httpx.Request) -> httpx.Response:
    if request.method == "GET":
        return httpx.Response(200, json=[{"name": "area_outage", "description": "d"}])
    return httpx.Response(503, json={"error": {"code": "unavailable", "message": "down"}})


@pytest.mark.parametrize("handler", [_unreachable, _forbidden, _creation_fails])
async def test_backoffice_failure_is_503_and_writes_nothing(
    settings: Settings, client_for: ClientFactory, db_engine: Engine, handler: Handler
) -> None:
    async with client_for(settings, httpx.MockTransport(handler)) as client:
        response = await client.post("/v1/sessions/demo")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "backoffice_unavailable"
    assert _user_count(db_engine) == 0


async def test_sandbox_is_deleted_when_storing_the_session_fails(
    client: httpx.AsyncClient,
    db_engine: Engine,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    provisioned: list[uuid.UUID] = []

    async def failing_store(
        db: AsyncSession, ttl_seconds: int, account_id: uuid.UUID, scenario: str
    ) -> sessions.IssuedSession:
        provisioned.append(account_id)
        raise RuntimeError("database write failed")

    monkeypatch.setattr(sessions, "create_demo_session", failing_store)
    response = await client.post("/v1/sessions/demo", json={"scenario": "area_outage"})
    assert response.status_code == 500
    assert _user_count(db_engine) == 0
    [account_id] = provisioned
    account = await _backoffice_account(backoffice_transport, backoffice_settings, str(account_id))
    assert account.status_code == 404
