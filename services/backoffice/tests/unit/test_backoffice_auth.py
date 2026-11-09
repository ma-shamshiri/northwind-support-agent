"""Token scopes, tested on the real app factory with test-only routes added.

The engine is created but never connects, so no database is needed. The real agent
and admin routers (later checkpoints) use the same `require_scope` dependency.
"""

import logging
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager

import httpx
import pytest
from fastapi import APIRouter, Depends, FastAPI
from pydantic import SecretStr

from northwind_backoffice.auth import Scope, TokenVerifier, require_scope
from northwind_backoffice.config import Settings
from northwind_backoffice.main import create_app

AGENT = "agent-token-not-real-0123456789abcdef"
ADMIN = "admin-token-not-real-0123456789abcdef"
PROVISIONER = "provisioner-token-not-real-0123456789"

# Same type as conftest.ClientFactory; test modules cannot import conftest.
ClientFactory = Callable[[FastAPI], AbstractAsyncContextManager[httpx.AsyncClient]]


def test_verifier_maps_each_token_to_its_scope() -> None:
    verifier = TokenVerifier(SecretStr(AGENT), SecretStr(ADMIN), SecretStr(PROVISIONER))
    assert verifier.scope_for(AGENT) == Scope.AGENT
    assert verifier.scope_for(ADMIN) == Scope.ADMIN
    assert verifier.scope_for(PROVISIONER) == Scope.PROVISIONER
    assert verifier.scope_for("") is None
    assert verifier.scope_for(AGENT + "x") is None
    assert verifier.scope_for(AGENT[:-1]) is None


def _app(settings: Settings) -> FastAPI:
    app = create_app(settings)
    agent = APIRouter(prefix="/v1/test", dependencies=[Depends(require_scope(Scope.AGENT))])
    admin = APIRouter(prefix="/v1/admin/test", dependencies=[Depends(require_scope(Scope.ADMIN))])
    either = APIRouter(
        prefix="/v1/admin/either",
        dependencies=[Depends(require_scope(Scope.ADMIN, Scope.PROVISIONER))],
    )

    @agent.get("")
    async def agent_route() -> dict[str, str]:
        return {"scope": "agent"}

    @admin.get("")
    async def admin_route() -> dict[str, str]:
        return {"scope": "admin"}

    @either.get("")
    async def either_route() -> dict[str, str]:
        return {"scope": "admin or provisioner"}

    app.include_router(agent)
    app.include_router(admin)
    app.include_router(either)
    return app


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


@pytest.mark.parametrize(
    ("path", "token_field", "status"),
    [
        ("/v1/test", "agent_token", 200),
        ("/v1/test", "admin_token", 403),
        ("/v1/test", "provisioner_token", 403),
        ("/v1/admin/test", "admin_token", 200),
        ("/v1/admin/test", "agent_token", 403),
        ("/v1/admin/test", "provisioner_token", 403),
        ("/v1/admin/either", "admin_token", 200),
        ("/v1/admin/either", "provisioner_token", 200),
        ("/v1/admin/either", "agent_token", 403),
    ],
)
async def test_each_route_accepts_only_its_scopes(
    offline_settings: Settings,
    client_for: ClientFactory,
    path: str,
    token_field: str,
    status: int,
) -> None:
    token: SecretStr = getattr(offline_settings, token_field)
    async with client_for(_app(offline_settings)) as client:
        response = await client.get(path, headers=_bearer(token.get_secret_value()))
    assert response.status_code == status
    if status == 403:
        assert response.json()["error"]["code"] == "forbidden"


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer "},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "Bearer unknown-token-0123456789abcdef0123"},
    ],
)
async def test_missing_or_unknown_token_is_401(
    offline_settings: Settings, client_for: ClientFactory, headers: dict[str, str]
) -> None:
    async with client_for(_app(offline_settings)) as client:
        for path in ("/v1/test", "/v1/admin/test", "/v1/admin/either"):
            response = await client.get(path, headers=headers)
            assert response.status_code == 401
            assert response.headers["WWW-Authenticate"] == "Bearer"
            assert response.json()["error"]["code"] == "unauthorized"


async def test_health_needs_no_token(offline_settings: Settings, client_for: ClientFactory) -> None:
    async with client_for(_app(offline_settings)) as client:
        assert (await client.get("/healthz")).status_code == 200


async def test_tokens_are_not_logged(
    offline_settings: Settings, client_for: ClientFactory, caplog: pytest.LogCaptureFixture
) -> None:
    agent = offline_settings.agent_token.get_secret_value()
    with caplog.at_level(logging.DEBUG):
        async with client_for(_app(offline_settings)) as client:
            await client.get("/v1/test", headers=_bearer(agent))
            await client.get("/v1/admin/test", headers=_bearer(agent))
            await client.get("/v1/test", headers=_bearer("wrong-token-0123456789abcdef0123"))
    assert agent not in caplog.text
    assert "wrong-token-0123456789abcdef0123" not in caplog.text
