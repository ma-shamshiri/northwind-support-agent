import hashlib
import logging
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from typing import Annotated

import httpx
import pytest
from fastapi import Depends, FastAPI
from sqlalchemy import Engine, text

from northwind_api.auth import CurrentPrincipal, require_role
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_api.models import Role
from northwind_api.security import hash_password
from northwind_api.sessions import Principal

pytestmark = pytest.mark.integration

OPERATOR_EMAIL = "op@example.com"
OPERATOR_PASSWORD = "operator-password-for-tests"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _insert_operator(engine: Engine) -> None:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', :email, :hash)"
            ),
            {"id": uuid.uuid4(), "email": OPERATOR_EMAIL, "hash": hash_password(OPERATOR_PASSWORD)},
        )


async def _demo_token(client: httpx.AsyncClient) -> str:
    response = await client.post("/v1/sessions/demo")
    assert response.status_code == 201
    token: str = response.json()["token"]
    return token


def _assert_unauthorized(response: httpx.Response) -> None:
    assert response.status_code == 401
    assert response.headers["www-authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"


async def test_demo_session_lifecycle(client: httpx.AsyncClient) -> None:
    created = await client.post("/v1/sessions/demo")
    assert created.status_code == 201
    body = created.json()
    assert body["token_type"] == "bearer"
    assert body["user"]["role"] == "demo_customer"
    assert body["user"]["email"] is None
    token = body["token"]

    me = await client.get("/v1/me", headers=_bearer(token))
    assert me.status_code == 200
    assert me.json() == {
        "id": body["user"]["id"],
        "role": "demo_customer",
        "email": None,
        "scenario": body["user"]["scenario"],
        "session_expires_at": body["expires_at"],
    }

    assert (await client.delete("/v1/sessions/current", headers=_bearer(token))).status_code == 204
    _assert_unauthorized(await client.get("/v1/me", headers=_bearer(token)))
    _assert_unauthorized(await client.delete("/v1/sessions/current", headers=_bearer(token)))


async def test_each_demo_session_is_a_new_user(client: httpx.AsyncClient) -> None:
    first = (await client.post("/v1/sessions/demo")).json()
    second = (await client.post("/v1/sessions/demo")).json()
    assert first["user"]["id"] != second["user"]["id"]
    assert first["token"] != second["token"]


async def test_session_ttls_follow_settings(
    client: httpx.AsyncClient, db_engine: Engine, settings: Settings
) -> None:
    _insert_operator(db_engine)
    demo = (await client.post("/v1/sessions/demo")).json()
    operator = (
        await client.post(
            "/v1/sessions/operator", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD}
        )
    ).json()
    now = datetime.now(UTC)
    expected = (
        (demo, timedelta(seconds=settings.demo_session_ttl_seconds)),
        (operator, timedelta(seconds=settings.operator_session_ttl_seconds)),
    )
    for body, ttl in expected:
        remaining = datetime.fromisoformat(body["expires_at"]) - now
        assert ttl - timedelta(minutes=1) < remaining <= ttl


async def test_only_the_token_hash_is_stored(client: httpx.AsyncClient, db_engine: Engine) -> None:
    token = await _demo_token(client)
    with db_engine.connect() as conn:
        stored = conn.execute(text("SELECT token_hash FROM sessions")).scalar_one()
        dump = conn.execute(text("SELECT row_to_json(s)::text FROM sessions s")).scalar_one()
    assert stored == hashlib.sha256(token.encode()).digest()
    assert token not in dump


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Authorization": "Bearer"},
        {"Authorization": "Bearer not-a-real-token"},
        {"Authorization": "Basic dXNlcjpwYXNz"},
        {"Authorization": "not-even-a-scheme"},
    ],
)
async def test_missing_or_invalid_token_is_rejected(
    client: httpx.AsyncClient, headers: dict[str, str]
) -> None:
    _assert_unauthorized(await client.get("/v1/me", headers=headers))


async def test_expired_session_is_rejected(client: httpx.AsyncClient, db_engine: Engine) -> None:
    token = await _demo_token(client)
    with db_engine.begin() as conn:
        conn.execute(text("UPDATE sessions SET expires_at = now() - interval '1 second'"))
    _assert_unauthorized(await client.get("/v1/me", headers=_bearer(token)))


async def test_operator_login(client: httpx.AsyncClient, db_engine: Engine) -> None:
    _insert_operator(db_engine)
    response = await client.post(
        "/v1/sessions/operator",
        # Email matching is case-insensitive.
        json={"email": "  OP@Example.com ", "password": OPERATOR_PASSWORD},
    )
    assert response.status_code == 201
    body = response.json()
    assert body["user"]["role"] == "operator"
    assert body["user"]["email"] == OPERATOR_EMAIL
    assert body["user"]["scenario"] is None
    me = await client.get("/v1/me", headers=_bearer(body["token"]))
    assert me.json()["role"] == "operator"


@pytest.mark.parametrize(
    ("email", "password"),
    [(OPERATOR_EMAIL, "wrong-password"), ("nobody@example.com", OPERATOR_PASSWORD)],
)
async def test_failed_operator_login_reveals_nothing(
    client: httpx.AsyncClient, db_engine: Engine, email: str, password: str
) -> None:
    # Wrong password and unknown email return the same response.
    _insert_operator(db_engine)
    response = await client.post(
        "/v1/sessions/operator", json={"email": email, "password": password}
    )
    assert response.status_code == 401
    assert response.json() == {
        "error": {
            "code": "invalid_credentials",
            "message": "Email or password is incorrect.",
            "details": None,
        }
    }


async def test_demo_customer_cannot_log_in_as_operator(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    await _demo_token(client)
    response = await client.post(
        "/v1/sessions/operator", json={"email": "demo@example.com", "password": "x"}
    )
    assert response.status_code == 401


@asynccontextmanager
async def _client_with_test_routes(
    settings: Settings, backoffice: httpx.AsyncBaseTransport
) -> AsyncIterator[httpx.AsyncClient]:
    """The real app plus routes that exist only in this test module."""
    app: FastAPI = create_app(settings, backoffice_transport=backoffice)

    @app.get("/v1/test/operator-only")
    async def operator_only(
        principal: Annotated[Principal, Depends(require_role(Role.OPERATOR))],
    ) -> dict[str, str]:
        return {"role": principal.role}

    @app.get("/v1/test/crash")
    async def crash(principal: CurrentPrincipal) -> None:
        raise RuntimeError("deliberate failure")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


async def test_role_requirement_rejects_other_roles(
    settings: Settings, db_engine: Engine, backoffice_transport: httpx.AsyncBaseTransport
) -> None:
    _insert_operator(db_engine)
    async with _client_with_test_routes(settings, backoffice_transport) as client:
        demo = await _demo_token(client)
        denied = await client.get("/v1/test/operator-only", headers=_bearer(demo))
        assert denied.status_code == 403
        assert denied.json()["error"]["code"] == "forbidden"

        login = await client.post(
            "/v1/sessions/operator", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD}
        )
        operator = login.json()["token"]
        allowed = await client.get("/v1/test/operator-only", headers=_bearer(operator))
        assert allowed.status_code == 200


async def test_tokens_and_passwords_are_never_logged(
    settings: Settings,
    caplog: pytest.LogCaptureFixture,
    backoffice_transport: httpx.AsyncBaseTransport,
) -> None:
    async with _client_with_test_routes(settings, backoffice_transport) as client:
        token = await _demo_token(client)
        bogus = "bogus-token-that-must-not-be-logged"
        password = "password-that-must-not-be-logged"
        # DEBUG on every logger, so nothing that could leak is filtered out.
        with caplog.at_level(logging.DEBUG):
            _assert_unauthorized(await client.get("/v1/me", headers=_bearer(bogus)))
            crashed = await client.get("/v1/test/crash", headers=_bearer(token))
            await client.post(
                "/v1/sessions/operator", json={"email": OPERATOR_EMAIL, "password": password}
            )
    assert crashed.status_code == 500
    # Proves the capture works: the crash itself was logged.
    assert "unhandled RuntimeError on GET /v1/test/crash" in caplog.text
    for secret in (token, bogus, password, hashlib.sha256(token.encode()).hexdigest()):
        assert secret not in caplog.text
    assert settings.database_url.get_secret_value() not in caplog.text


async def test_cors_allows_only_configured_origins(
    settings: Settings, backoffice_transport: httpx.AsyncBaseTransport
) -> None:
    allowed_origin = "http://localhost:3000"
    configured = settings.model_copy(update={"cors_allowed_origins": [allowed_origin]})
    app = create_app(configured, backoffice_transport=backoffice_transport)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            preflight = {"Access-Control-Request-Method": "POST"}
            ok = await client.options(
                "/v1/sessions/demo", headers={"Origin": allowed_origin, **preflight}
            )
            assert ok.status_code == 200
            assert ok.headers["access-control-allow-origin"] == allowed_origin
            assert "access-control-allow-credentials" not in ok.headers

            other = await client.options(
                "/v1/sessions/demo", headers={"Origin": "https://evil.example", **preflight}
            )
            assert other.status_code == 400
            assert "access-control-allow-origin" not in other.headers
