from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr

from northwind_backoffice.config import Settings
from northwind_backoffice.main import create_app

# Same type as conftest.ClientFactory; test modules cannot import conftest.
ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]

pytestmark = pytest.mark.integration

# Port 1 is reserved and nothing listens on it, so connections are refused at once:
# a fast, deterministic stand-in for a database that is down.
_CLOSED_POSTGRES = SecretStr("postgresql+psycopg://nobody@127.0.0.1:1/nothing_test")


async def test_healthz_is_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_is_ready_with_postgres_up(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok"}}


async def test_readyz_fails_when_postgres_is_down(
    settings: Settings, client_for: ClientFactory
) -> None:
    down = settings.model_copy(update={"database_url": _CLOSED_POSTGRES})
    async with client_for(create_app(down)) as client:
        response = await client.get("/readyz")
        assert response.status_code == 503
        assert response.json() == {"status": "not_ready", "checks": {"postgres": "unavailable"}}
        # Liveness does not depend on Postgres.
        assert (await client.get("/healthz")).status_code == 200


async def test_unknown_v1_route_is_404_in_envelope(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/nothing-here")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"
