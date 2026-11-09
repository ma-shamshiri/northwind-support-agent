from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx
import pytest
from pydantic import SecretStr

from northwind_api.config import Settings

# Same type as conftest.ClientFactory; test modules cannot import conftest.
ClientFactory = Callable[[Settings], AbstractAsyncContextManager[httpx.AsyncClient]]

pytestmark = pytest.mark.integration

# Port 1 is reserved and nothing listens on it locally or in CI, so connections are
# refused immediately: a fast, deterministic stand-in for a dependency that is down.
_CLOSED_POSTGRES = SecretStr("postgresql+psycopg://nobody@127.0.0.1:1/nothing_test")
_CLOSED_REDIS = SecretStr("redis://127.0.0.1:1/0")


async def test_healthz_is_ok(client: httpx.AsyncClient) -> None:
    response = await client.get("/healthz")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


async def test_readyz_is_ready_with_dependencies_up(client: httpx.AsyncClient) -> None:
    response = await client.get("/readyz")
    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"postgres": "ok", "redis": "ok"}}


async def test_readyz_fails_when_postgres_is_down(
    settings: Settings, client_for: ClientFactory
) -> None:
    down = settings.model_copy(update={"database_url": _CLOSED_POSTGRES})
    async with client_for(down) as client:
        response = await client.get("/readyz")
        assert response.status_code == 503
        assert response.json() == {
            "status": "not_ready",
            "checks": {"postgres": "unavailable", "redis": "ok"},
        }
        # Liveness does not depend on Postgres.
        assert (await client.get("/healthz")).status_code == 200


async def test_readyz_fails_when_redis_is_down(
    settings: Settings, client_for: ClientFactory
) -> None:
    down = settings.model_copy(update={"redis_url": _CLOSED_REDIS})
    async with client_for(down) as client:
        response = await client.get("/readyz")
        assert response.status_code == 503
        assert response.json()["checks"] == {"postgres": "ok", "redis": "unavailable"}
