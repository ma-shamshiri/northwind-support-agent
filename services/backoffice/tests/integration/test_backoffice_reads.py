"""Read routes against sandboxes provisioned through the admin API."""

import uuid
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from datetime import UTC, datetime, timedelta
from zoneinfo import ZoneInfo

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy import Connection, Engine, text

from northwind_backoffice.config import Settings
from northwind_backoffice.main import create_app

# Same type as conftest.ClientFactory; test modules cannot import conftest.
ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]

pytestmark = pytest.mark.integration

ZONE = ZoneInfo("America/Chicago")


async def _provision(
    client: httpx.AsyncClient, admin_headers: dict[str, str], scenario: str
) -> str:
    response = await client.post(
        "/v1/admin/sandboxes", json={"scenario": scenario}, headers=admin_headers
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert body["scenario"] == scenario
    return str(body["account_id"])


async def _get(client: httpx.AsyncClient, path: str, headers: dict[str, str]) -> httpx.Response:
    return await client.get(path, headers=headers)


async def test_plans_catalogue(client: httpx.AsyncClient, agent_headers: dict[str, str]) -> None:
    response = await _get(client, "/v1/plans", agent_headers)
    assert response.status_code == 200
    assert [(p["id"], p["monthly_price_cents"]) for p in response.json()] == [
        ("fiber-300", 4500),
        ("fiber-1000", 6500),
        ("fiber-2000", 9000),
    ]


async def test_scenarios_are_listed(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await _get(client, "/v1/admin/scenarios", admin_headers)
    assert response.status_code == 200
    random = {"area_outage", "evening_disconnects", "near_credit_limit", "billing_question"}
    evaluation = {"past_outage", "booked_visit", "injected_name", "injected_invoice"}
    listed = {s["name"]: s["random_choice"] for s in response.json()}
    assert listed == {name: name in random for name in random | evaluation}


async def test_unknown_scenario_is_rejected(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/v1/admin/sandboxes", json={"scenario": "nope"}, headers=admin_headers
    )
    assert response.status_code == 422


async def test_account_summary_hides_the_scenario(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "billing_question")
    response = await _get(client, f"/v1/accounts/{account_id}", agent_headers)
    assert response.status_code == 200
    body = response.json()
    assert body["id"] == account_id
    assert body["customer_name"] == "Elena Fischer"
    assert body["status"] == "active"
    assert body["plan"]["id"] == "fiber-300"
    assert body["service_area"]["name"] == "Maple Grove"
    assert body["service_area"]["timezone"] == "America/Chicago"
    assert "scenario" not in body


async def test_evening_disconnect_pattern_is_visible(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "evening_disconnects")
    devices = (await _get(client, f"/v1/accounts/{account_id}/devices", agent_headers)).json()
    assert len(devices) == 1
    assert devices[0]["model"] == "Northwind NW-G5 gateway"

    since = (datetime.now(UTC) - timedelta(days=14, hours=12)).isoformat()
    response = await client.get(
        f"/v1/accounts/{account_id}/devices/{devices[0]['id']}/connection-events",
        params={"since": since},
        headers=agent_headers,
    )
    assert response.status_code == 200
    events = response.json()
    drops = [e for e in events if e["kind"] == "disconnected"]
    assert (
        len({datetime.fromisoformat(d["occurred_at"]).astimezone(ZONE).date() for d in drops}) >= 13
    )
    for drop in drops:
        assert 19 <= datetime.fromisoformat(drop["occurred_at"]).astimezone(ZONE).hour < 23
    times = [e["occurred_at"] for e in events]
    assert times == sorted(times)


async def test_connection_events_window_and_limit(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "evening_disconnects")
    devices = (await _get(client, f"/v1/accounts/{account_id}/devices", agent_headers)).json()
    path = f"/v1/accounts/{account_id}/devices/{devices[0]['id']}/connection-events"

    default = (await _get(client, path, agent_headers)).json()
    week_ago = datetime.now(UTC) - timedelta(days=7, minutes=1)
    assert default
    assert all(datetime.fromisoformat(e["occurred_at"]) >= week_ago for e in default)

    limited = await client.get(path, params={"limit": 3}, headers=agent_headers)
    assert len(limited.json()) == 3

    too_old = (datetime.now(UTC) - timedelta(days=31)).isoformat()
    response = await client.get(path, params={"since": too_old}, headers=agent_headers)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "since_invalid"

    naive = await client.get(path, params={"since": "2026-11-01T00:00:00"}, headers=agent_headers)
    assert naive.status_code == 422
    assert naive.json()["error"]["code"] == "since_invalid"


async def test_outages_come_from_the_accounts_own_area(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    outage_account = await _provision(client, admin_headers, "area_outage")
    healthy_account = await _provision(client, admin_headers, "billing_question")

    outages = (await _get(client, f"/v1/accounts/{outage_account}/outages", agent_headers)).json()
    assert [o["status"] for o in outages] == ["identified", "resolved"]
    assert outages[0]["ended_at"] is None

    other = await _get(client, f"/v1/accounts/{healthy_account}/outages", agent_headers)
    assert other.json() == []


async def test_appointment_slots(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "area_outage")
    slots = (
        await _get(client, f"/v1/accounts/{account_id}/appointment-slots", agent_headers)
    ).json()
    # Slots start tomorrow; 14 days ahead covers 13 or 14 of them, two windows each.
    assert 26 <= len(slots) <= 28
    assert all(slot["seats_available"] == 2 for slot in slots)
    starts = [slot["starts_at"] for slot in slots]
    assert starts == sorted(starts)

    two_days = await client.get(
        f"/v1/accounts/{account_id}/appointment-slots",
        params={"days": 2},
        headers=agent_headers,
    )
    assert 2 <= len(two_days.json()) <= 4

    appointments = await _get(client, f"/v1/accounts/{account_id}/appointments", agent_headers)
    assert appointments.json() == []


async def test_full_and_too_soon_slots_are_not_listed(
    client: httpx.AsyncClient,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    account_id = await _provision(client, admin_headers, "area_outage")
    path = f"/v1/accounts/{account_id}/appointment-slots"
    first, second, *_ = (await _get(client, path, agent_headers)).json()
    with db_engine.begin() as conn:
        # Fill the first slot's two seats directly, and move the second slot to
        # start within the minimum booking lead.
        for seat in (1, 2):
            conn.execute(
                text(
                    "INSERT INTO appointments (id, account_id, slot_id, seat_no, status, reason)"
                    " VALUES (:id, :account, :slot, :seat, 'booked', 'test')"
                ),
                {
                    "id": uuid.uuid4(),
                    "account": account_id if seat == 1 else _new_account(conn, account_id),
                    "slot": first["id"],
                    "seat": seat,
                },
            )
        conn.execute(
            text(
                "UPDATE appointment_slots SET starts_at = now() + interval '30 minutes'"
                " WHERE id = :id"
            ),
            {"id": second["id"]},
        )
    listed = {slot["id"] for slot in (await _get(client, path, agent_headers)).json()}
    assert first["id"] not in listed
    assert second["id"] not in listed

    appointments = (
        await _get(client, f"/v1/accounts/{account_id}/appointments", agent_headers)
    ).json()
    assert [(a["status"], a["slot_id"]) for a in appointments] == [("booked", first["id"])]


def _new_account(conn: Connection, like_account: str) -> uuid.UUID:
    """A second account in the same area, created by copying the first."""
    account_id = uuid.uuid4()
    conn.execute(
        text(
            "INSERT INTO accounts (id, customer_name, service_area_id, plan_id, status, scenario)"
            " SELECT :id, 'Neighbour', service_area_id, plan_id, status, scenario"
            " FROM accounts WHERE id = :like"
        ),
        {"id": account_id, "like": like_account},
    )
    return account_id


async def test_invoices_with_one_off_charge(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "billing_question")
    invoices = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers)).json()
    assert [i["status"] for i in invoices] == ["open", "paid", "paid"]
    latest = invoices[0]
    assert latest["total_cents"] == 4500 + 4900
    assert [(line["kind"], line["amount_cents"]) for line in latest["lines"]] == [
        ("recurring", 4500),
        ("one_off", 4900),
    ]
    assert [i["total_cents"] for i in invoices[1:]] == [4500, 4500]


async def test_credits_near_the_limit(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "near_credit_limit")
    credits = (await _get(client, f"/v1/accounts/{account_id}/credits", agent_headers)).json()
    assert [(c["amount_cents"], c["reason_code"]) for c in credits] == [
        (5000, "service_issue"),
        (4000, "outage"),
    ]
    invoices = (await _get(client, f"/v1/accounts/{account_id}/invoices", agent_headers)).json()
    assert {c["invoice_id"] for c in credits} == {invoices[0]["id"], invoices[1]["id"]}


async def test_unknown_account_and_other_accounts_device_are_404(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    unknown = await _get(client, f"/v1/accounts/{uuid.uuid4()}/devices", agent_headers)
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "account_not_found"

    first = await _provision(client, admin_headers, "evening_disconnects")
    second = await _provision(client, admin_headers, "billing_question")
    device = (await _get(client, f"/v1/accounts/{first}/devices", agent_headers)).json()[0]
    response = await _get(
        client, f"/v1/accounts/{second}/devices/{device['id']}/connection-events", agent_headers
    )
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "device_not_found"

    malformed = await _get(client, "/v1/accounts/not-a-uuid", agent_headers)
    assert malformed.status_code == 422


def _v1_paths(app: FastAPI) -> list[tuple[str, str]]:
    """Every /v1 operation in the OpenAPI document as (method, concrete path), with
    path parameters filled with random UUIDs."""
    routes: list[tuple[str, str]] = []
    for path, operations in app.openapi()["paths"].items():
        if not path.startswith("/v1"):
            continue
        concrete = path
        for name in ("account_id", "device_id", "appointment_id"):
            concrete = concrete.replace("{" + name + "}", str(uuid.uuid4()))
        routes.extend((method.upper(), concrete) for method in operations)
    return routes


async def test_every_v1_route_enforces_its_scope(
    settings: Settings, client_for: ClientFactory
) -> None:
    app = create_app(settings.model_copy(update={"admin_reset_enabled": True}))
    agent = {"Authorization": f"Bearer {settings.agent_token.get_secret_value()}"}
    admin = {"Authorization": f"Bearer {settings.admin_token.get_secret_value()}"}
    provisioner = {"Authorization": f"Bearer {settings.provisioner_token.get_secret_value()}"}
    routes = _v1_paths(app)
    assert len(routes) >= 13
    async with client_for(app) as client:
        for method, path in routes:
            wrong = agent if path.startswith("/v1/admin") else admin
            response = await client.request(method, path, headers=wrong)
            assert response.status_code == 403, (method, path)
            missing = await client.request(method, path)
            assert missing.status_code == 401, (method, path)
            # The provisioner may manage sandboxes only: not reset, not business routes.
            sandbox_route = path.startswith(("/v1/admin/scenarios", "/v1/admin/sandboxes"))
            by_provisioner = await client.request(method, path, headers=provisioner)
            assert (by_provisioner.status_code == 403) is not sandbox_route, (method, path)


async def test_provisioner_manages_sandboxes(
    client: httpx.AsyncClient,
    provisioner_headers: dict[str, str],
    agent_headers: dict[str, str],
) -> None:
    scenarios = await client.get("/v1/admin/scenarios", headers=provisioner_headers)
    assert scenarios.status_code == 200
    assert "evening_disconnects" in {s["name"] for s in scenarios.json()}
    account_id = await _provision(client, provisioner_headers, "evening_disconnects")
    assert (await _get(client, f"/v1/accounts/{account_id}", agent_headers)).status_code == 200
    deleted = await client.delete(f"/v1/admin/sandboxes/{account_id}", headers=provisioner_headers)
    assert deleted.status_code == 204
    assert (await _get(client, f"/v1/accounts/{account_id}", agent_headers)).status_code == 404


async def test_delete_sandbox_removes_it(
    client: httpx.AsyncClient, agent_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    account_id = await _provision(client, admin_headers, "area_outage")
    deleted = await client.delete(f"/v1/admin/sandboxes/{account_id}", headers=admin_headers)
    assert deleted.status_code == 204
    assert (await _get(client, f"/v1/accounts/{account_id}", agent_headers)).status_code == 404
    again = await client.delete(f"/v1/admin/sandboxes/{account_id}", headers=admin_headers)
    assert again.status_code == 404


async def test_reset_is_not_mounted_by_default(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await client.post("/v1/admin/reset", headers=admin_headers)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_reset_when_enabled_deletes_sandboxes_and_keeps_plans(
    settings: Settings,
    client_for: ClientFactory,
    admin_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    app = create_app(settings.model_copy(update={"admin_reset_enabled": True}))
    async with client_for(app) as client:
        await _provision(client, admin_headers, "area_outage")
        await _provision(client, admin_headers, "near_credit_limit")
        response = await client.post("/v1/admin/reset", headers=admin_headers)
    assert response.status_code == 204
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM accounts")) == 0
        assert conn.scalar(text("SELECT count(*) FROM service_areas")) == 0
        assert conn.scalar(text("SELECT count(*) FROM plans")) == 3
