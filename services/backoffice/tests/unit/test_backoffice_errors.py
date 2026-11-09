"""Error format, tested on a minimal app with no database."""

import logging

import httpx
import pytest
from fastapi import FastAPI
from pydantic import BaseModel

from northwind_backoffice.errors import ApiError, install_error_handlers


class _Body(BaseModel):
    password: str
    count: int


def _app() -> FastAPI:
    app = FastAPI()
    install_error_handlers(app)

    @app.get("/conflict")
    async def conflict() -> None:
        raise ApiError(409, "something_conflicts", "It conflicts.")

    @app.post("/validate")
    async def validate(body: _Body) -> None:
        return None

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("unexpected")

    return app


async def _request(
    method: str,
    path: str,
    json: dict[str, object] | None = None,
    headers: dict[str, str] | None = None,
) -> httpx.Response:
    transport = httpx.ASGITransport(app=_app(), raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        return await client.request(method, path, json=json, headers=headers)


async def test_api_error_uses_envelope() -> None:
    response = await _request("GET", "/conflict")
    assert response.status_code == 409
    assert response.json() == {
        "error": {"code": "something_conflicts", "message": "It conflicts.", "details": None}
    }


async def test_unknown_route_uses_envelope() -> None:
    response = await _request("GET", "/missing")
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


async def test_wrong_method_uses_envelope() -> None:
    response = await _request("DELETE", "/conflict")
    assert response.status_code == 405
    assert response.json()["error"]["code"] == "method_not_allowed"


async def test_validation_error_lists_fields_without_echoing_input() -> None:
    response = await _request(
        "POST", "/validate", json={"password": "hunter2-not-echoed", "count": "x"}
    )
    assert response.status_code == 422
    error = response.json()["error"]
    assert error["code"] == "validation_error"
    assert error["details"] == [
        {
            "loc": ["body", "count"],
            "message": "Input should be a valid integer, unable to parse string as an integer",
            "type": "int_parsing",
        }
    ]
    assert "hunter2-not-echoed" not in response.text


async def test_unhandled_error_returns_500_and_logs_route(
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.ERROR, logger="northwind_backoffice.errors"):
        response = await _request(
            "GET", "/boom", headers={"Authorization": "Bearer tok-not-logged"}
        )
    assert response.status_code == 500
    assert response.json()["error"] == {
        "code": "internal_error",
        "message": "Internal server error.",
        "details": None,
    }
    assert "unhandled RuntimeError on GET /boom" in caplog.text
    assert "tok-not-logged" not in caplog.text
