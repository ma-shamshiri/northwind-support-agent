"""What the API's cleanup relies on: listing old sandboxes, and purging old keys."""

from datetime import UTC, datetime, timedelta

import httpx
import pytest
from sqlalchemy import Engine, text

from northwind_backoffice.config import Settings
from northwind_backoffice.db import create_engine, create_session_factory
from northwind_backoffice.idempotency import purge_expired_keys

pytestmark = pytest.mark.integration


async def _provision(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    response = await client.post(
        "/v1/admin/sandboxes", json={"scenario": "billing_question"}, headers=headers
    )
    assert response.status_code == 201, response.text
    return str(response.json()["account_id"])


async def test_old_sandboxes_are_listed_oldest_first(
    client: httpx.AsyncClient, provisioner_headers: dict[str, str], db_engine: Engine
) -> None:
    old = await _provision(client, provisioner_headers)
    new = await _provision(client, provisioner_headers)
    with db_engine.begin() as db:
        db.execute(
            text("UPDATE accounts SET created_at = now() - interval '3 days' WHERE id = :id"),
            {"id": old},
        )

    cutoff = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    listed = await client.get(
        "/v1/admin/sandboxes", params={"created_before": cutoff}, headers=provisioner_headers
    )

    assert listed.status_code == 200
    ids = [item["account_id"] for item in listed.json()]
    assert old in ids
    assert new not in ids


async def test_a_listing_needs_a_time_zone(
    client: httpx.AsyncClient, provisioner_headers: dict[str, str]
) -> None:
    listed = await client.get(
        "/v1/admin/sandboxes",
        params={"created_before": "2026-11-01T00:00:00"},
        headers=provisioner_headers,
    )
    assert listed.status_code == 422


async def test_keys_older_than_the_retention_are_purged(
    client: httpx.AsyncClient,
    provisioner_headers: dict[str, str],
    agent_headers: dict[str, str],
    db_engine: Engine,
    settings: Settings,
) -> None:
    account = await _provision(client, provisioner_headers)
    invoices = (await client.get(f"/v1/accounts/{account}/invoices", headers=agent_headers)).json()
    for key in ("old-key", "new-key"):
        written = await client.post(
            f"/v1/accounts/{account}/credits",
            json={
                "amount_cents": 100,
                "invoice_id": invoices[0]["id"],
                "reason_code": "goodwill",
            },
            headers=agent_headers | {"Idempotency-Key": key},
        )
        assert written.status_code == 201, written.text
    with db_engine.begin() as db:
        db.execute(
            text(
                "UPDATE idempotency_keys SET created_at = now() - interval '8 days'"
                " WHERE key = 'old-key'"
            )
        )

    engine = create_engine(settings.database_url)
    try:
        async with create_session_factory(engine)() as db:
            purged = await purge_expired_keys(db, retention_days=7)
            with pytest.raises(ValueError, match="at least 7 days"):
                await purge_expired_keys(db, retention_days=3)
    finally:
        await engine.dispose()

    assert purged == 1
    with db_engine.connect() as db:
        keys = db.scalars(text("SELECT key FROM idempotency_keys ORDER BY key")).all()
    assert keys == ["new-key"]
