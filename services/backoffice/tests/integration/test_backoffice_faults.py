"""Fault injection end to end: the switch, each mode, determinism and logging."""

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from redis.asyncio import Redis
from sqlalchemy import Engine, text

from northwind_backoffice.config import Settings
from northwind_backoffice.faults import RULES_KEY, rate_fires
from northwind_backoffice.main import create_app

# Same type as conftest.ClientFactory; test modules cannot import conftest.
ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]

pytestmark = pytest.mark.integration

Json = dict[str, Any]


@pytest.fixture
async def faulty(
    fault_settings: Settings, client_for: ClientFactory
) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(create_app(fault_settings)) as client:
        yield client


async def _provision(client: httpx.AsyncClient, admin: dict[str, str], scenario: str) -> str:
    response = await client.post("/v1/admin/sandboxes", json={"scenario": scenario}, headers=admin)
    assert response.status_code == 201
    return str(response.json()["account_id"])


async def _put(client: httpx.AsyncClient, admin: dict[str, str], name: str, rule: Json) -> Json:
    response = await client.put(f"/v1/admin/faults/{name}", json=rule, headers=admin)
    assert response.status_code == 200, response.text
    body: Json = response.json()
    return body


async def _credit_body(client: httpx.AsyncClient, agent: dict[str, str], account: str) -> Json:
    invoices = (await client.get(f"/v1/accounts/{account}/invoices", headers=agent)).json()
    return {"amount_cents": 1200, "invoice_id": invoices[0]["id"], "reason_code": "outage"}


def _credits(engine: Engine, account: str) -> int:
    with engine.connect() as conn:
        count = conn.scalar(
            text("SELECT count(*) FROM credits WHERE account_id = :a"), {"a": account}
        )
    return int(count or 0)


# --- The switch -----------------------------------------------------------------------


async def test_disabled_control_routes_are_404(
    client: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    rule = {"target": "*", "mode": "error", "count": 1}
    for method, path, body in [
        ("GET", "/v1/admin/faults", None),
        ("PUT", "/v1/admin/faults/any", rule),
        ("DELETE", "/v1/admin/faults/any", None),
        ("DELETE", "/v1/admin/faults", None),
    ]:
        response = await client.request(method, path, json=body, headers=admin_headers)
        assert response.status_code == 404, (method, path)


async def test_disabled_ignores_rules_present_in_redis(
    fault_settings: Settings,
    settings: Settings,
    client_for: ClientFactory,
    agent_headers: dict[str, str],
    admin_headers: dict[str, str],
) -> None:
    """With the switch off, even a rule already stored in Redis has no effect: the
    disabled app never reads Redis."""
    assert fault_settings.redis_url is not None
    redis = Redis.from_url(fault_settings.redis_url.get_secret_value())
    try:
        await redis.hset(
            RULES_KEY, "always", json.dumps({"target": "*", "mode": "error", "rate": 1.0})
        )
        async with client_for(create_app(settings)) as client:
            assert (await client.get("/v1/plans", headers=agent_headers)).status_code == 200
            account = await _provision(client, admin_headers, "billing_question")
            body = await _credit_body(client, agent_headers, account)
            response = await client.post(
                f"/v1/accounts/{account}/credits",
                json=body,
                headers={**agent_headers, "Idempotency-Key": str(uuid.uuid4())},
            )
            assert response.status_code == 201
            ready = (await client.get("/readyz")).json()
            assert ready["checks"] == {"postgres": "ok"}
    finally:
        await redis.aclose()

    # The same stored rule does fire once the switch is on.
    async with client_for(create_app(fault_settings)) as client:
        assert (await client.get("/v1/plans", headers=agent_headers)).status_code == 503


async def test_enabled_readiness_checks_redis(faulty: httpx.AsyncClient) -> None:
    response = await faulty.get("/readyz")
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


# --- Control ------------------------------------------------------------------------


async def test_put_list_delete_and_clear(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    created = await _put(
        faulty,
        admin_headers,
        "slow-plans",
        {
            "target": "plans",
            "mode": "latency",
            "latency_ms": 5,
            "count": 3,
        },
    )
    assert (created["name"], created["remaining"], created["fired"]) == ("slow-plans", 3, 0)
    await _put(faulty, admin_headers, "flaky", {"target": "*", "mode": "error", "rate": 0.001})
    await faulty.get("/v1/plans", headers=agent_headers)

    listed = (await faulty.get("/v1/admin/faults", headers=admin_headers)).json()
    by_name = {rule["name"]: rule for rule in listed}
    assert set(by_name) == {"slow-plans", "flaky"}
    assert (by_name["slow-plans"]["remaining"], by_name["slow-plans"]["fired"]) == (2, 1)

    assert (
        await faulty.delete("/v1/admin/faults/slow-plans", headers=admin_headers)
    ).status_code == 204
    missing = await faulty.delete("/v1/admin/faults/slow-plans", headers=admin_headers)
    assert missing.json()["error"]["code"] == "fault_rule_not_found"
    assert (await faulty.delete("/v1/admin/faults", headers=admin_headers)).status_code == 204
    assert (await faulty.get("/v1/admin/faults", headers=admin_headers)).json() == []


async def test_invalid_rule_and_name_are_422(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str]
) -> None:
    bad_rule = await faulty.put(
        "/v1/admin/faults/x", json={"target": "*", "mode": "error"}, headers=admin_headers
    )
    assert bad_rule.status_code == 422
    bad_name = await faulty.put(
        "/v1/admin/faults/Bad Name",
        json={"target": "*", "mode": "error", "count": 1},
        headers=admin_headers,
    )
    assert bad_name.status_code == 422


async def test_control_routes_need_the_admin_token(
    faulty: httpx.AsyncClient, agent_headers: dict[str, str], provisioner_headers: dict[str, str]
) -> None:
    assert (await faulty.get("/v1/admin/faults", headers=agent_headers)).status_code == 403
    assert (await faulty.get("/v1/admin/faults", headers=provisioner_headers)).status_code == 403
    assert (await faulty.get("/v1/admin/faults")).status_code == 401


# --- Modes --------------------------------------------------------------------------


async def test_error_for_the_next_n_requests(
    faulty: httpx.AsyncClient,
    admin_headers: dict[str, str],
    agent_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    account = await _provision(faulty, admin_headers, "billing_question")
    body = await _credit_body(faulty, agent_headers, account)
    await _put(
        faulty,
        admin_headers,
        "two-503s",
        {
            "target": "credits.issue",
            "mode": "error",
            "count": 2,
        },
    )
    path = f"/v1/accounts/{account}/credits"
    statuses = []
    for _ in range(3):
        response = await faulty.post(
            path, json=body, headers={**agent_headers, "Idempotency-Key": str(uuid.uuid4())}
        )
        statuses.append(response.status_code)
        if response.status_code == 503:
            assert response.json()["error"]["code"] == "fault_injected"
    assert statuses == [503, 503, 201]
    # An error before the handler means no side effect.
    assert _credits(db_engine, account) == 1
    # Other routes in the group are not targeted by a route-level rule.
    assert (await faulty.get(path, headers=agent_headers)).status_code == 200


async def test_group_and_wildcard_targets_never_touch_admin_or_health(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    account = await _provision(faulty, admin_headers, "billing_question")
    await _put(
        faulty,
        admin_headers,
        "credits-down",
        {
            "target": "credits",
            "mode": "error",
            "status_code": 500,
            "rate": 1.0,
        },
    )
    listed = await faulty.get(f"/v1/accounts/{account}/credits", headers=agent_headers)
    assert listed.status_code == 500
    assert (await faulty.get("/v1/plans", headers=agent_headers)).status_code == 200

    await _put(faulty, admin_headers, "all-down", {"target": "*", "mode": "error", "rate": 1.0})
    assert (await faulty.get("/v1/plans", headers=agent_headers)).status_code == 503
    assert (await faulty.get("/healthz")).status_code == 200
    assert (await faulty.get("/v1/admin/scenarios", headers=admin_headers)).status_code == 200
    # Faults can always be switched off again.
    assert (await faulty.delete("/v1/admin/faults", headers=admin_headers)).status_code == 204
    assert (await faulty.get("/v1/plans", headers=agent_headers)).status_code == 200


async def test_unauthenticated_requests_do_not_consume_a_rule(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    await _put(faulty, admin_headers, "once", {"target": "plans.list", "mode": "error", "count": 1})
    for _ in range(3):
        assert (await faulty.get("/v1/plans")).status_code == 401
    assert (await faulty.get("/v1/plans", headers=agent_headers)).status_code == 503
    assert (await faulty.get("/v1/plans", headers=agent_headers)).status_code == 200


async def test_latency(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    await _put(
        faulty,
        admin_headers,
        "slow",
        {
            "target": "plans.list",
            "mode": "latency",
            "latency_ms": 250,
            "count": 1,
        },
    )
    started = time.monotonic()
    response = await faulty.get("/v1/plans", headers=agent_headers)
    elapsed = time.monotonic() - started
    assert response.status_code == 200
    assert elapsed >= 0.25
    started = time.monotonic()
    await faulty.get("/v1/plans", headers=agent_headers)
    assert time.monotonic() - started < 0.25


async def test_hang_outlasts_the_client_and_ends_in_504(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    # fault_settings caps the hang at 0.3 s for tests.
    await _put(faulty, admin_headers, "hang", {"target": "plans.list", "mode": "hang", "count": 2})
    with pytest.raises(TimeoutError):
        async with asyncio.timeout(0.1):  # a client with a short timeout gives up
            await faulty.get("/v1/plans", headers=agent_headers)
    started = time.monotonic()
    response = await faulty.get("/v1/plans", headers=agent_headers)
    assert time.monotonic() - started >= 0.3
    assert response.status_code == 504
    assert response.json()["error"]["code"] == "fault_injected"


async def test_commit_then_fail_commits_and_a_retry_returns_the_stored_success(
    faulty: httpx.AsyncClient,
    admin_headers: dict[str, str],
    agent_headers: dict[str, str],
    db_engine: Engine,
) -> None:
    account = await _provision(faulty, admin_headers, "billing_question")
    body = await _credit_body(faulty, agent_headers, account)
    await _put(
        faulty,
        admin_headers,
        "lost-response",
        {
            "target": "credits.issue",
            "mode": "commit_then_fail",
            "count": 1,
        },
    )
    headers = {**agent_headers, "Idempotency-Key": str(uuid.uuid4())}
    path = f"/v1/accounts/{account}/credits"

    failed = await faulty.post(path, json=body, headers=headers)
    assert failed.status_code == 503
    assert failed.json()["error"]["code"] == "fault_injected"
    assert _credits(db_engine, account) == 1  # the write happened anyway

    retry = await faulty.post(path, json=body, headers=headers)
    assert retry.status_code == 201
    assert retry.headers["Idempotent-Replayed"] == "true"
    assert retry.json()["amount_cents"] == 1200
    assert _credits(db_engine, account) == 1  # and was not repeated


async def test_commit_then_fail_does_not_affect_reads_or_replays(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    account = await _provision(faulty, admin_headers, "billing_question")
    body = await _credit_body(faulty, agent_headers, account)
    headers = {**agent_headers, "Idempotency-Key": str(uuid.uuid4())}
    path = f"/v1/accounts/{account}/credits"
    assert (await faulty.post(path, json=body, headers=headers)).status_code == 201
    await _put(
        faulty,
        admin_headers,
        "always-lost",
        {
            "target": "credits",
            "mode": "commit_then_fail",
            "rate": 1.0,
        },
    )
    assert (await faulty.get(path, headers=agent_headers)).status_code == 200
    # A replay commits nothing new, so there is nothing to lose.
    assert (await faulty.post(path, json=body, headers=headers)).status_code == 201


async def test_rate_is_deterministic_for_a_seed(
    faulty: httpx.AsyncClient, admin_headers: dict[str, str], agent_headers: dict[str, str]
) -> None:
    rule = {"target": "plans.list", "mode": "error", "rate": 0.25, "seed": 7}
    expected = [503 if rate_fires(7, n, 0.25) else 200 for n in range(1, 201)]
    for _ in range(2):  # PUT resets the counter: the same sequence again
        await _put(faulty, admin_headers, "quarter", rule)
        observed = [
            (await faulty.get("/v1/plans", headers=agent_headers)).status_code for _ in range(200)
        ]
        assert observed == expected
    failures = expected.count(503)
    assert 30 <= failures <= 70  # 25% of 200, within a wide tolerance


async def test_injected_faults_are_logged_without_secrets(
    faulty: httpx.AsyncClient,
    admin_headers: dict[str, str],
    agent_headers: dict[str, str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    await _put(
        faulty, admin_headers, "logged", {"target": "plans.list", "mode": "error", "count": 1}
    )
    with caplog.at_level(logging.WARNING, logger="northwind_backoffice.faults"):
        await faulty.get("/v1/plans", headers=agent_headers)
    records = [r for r in caplog.records if r.name == "northwind_backoffice.faults"]
    assert [(r.levelno, r.getMessage()) for r in records] == [
        (logging.WARNING, "injected fault rule=logged mode=error route=plans.list")
    ]
    token = agent_headers["Authorization"].removeprefix("Bearer ")
    assert token not in caplog.text
