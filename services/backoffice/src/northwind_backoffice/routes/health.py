"""Liveness and readiness endpoints, at the root, unversioned and without a token.

Probes are not clients: Kubernetes calls them without credentials. Liveness checks
nothing beyond the process, so a database outage does not restart every pod;
readiness checks the dependencies needed to serve requests.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from northwind_backoffice.readiness import Check, postgres_check, redis_check, run_checks
from northwind_backoffice.state import AppState, get_state

router = APIRouter(tags=["health"])


class LivenessResponse(BaseModel):
    status: Literal["ok"]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "unavailable"]]


@router.get("/healthz")
async def healthz() -> LivenessResponse:
    return LivenessResponse(status="ok")


@router.get("/readyz", responses={503: {"model": ReadinessResponse}})
async def readyz(state: Annotated[AppState, Depends(get_state)]) -> JSONResponse:
    checks: dict[str, Check] = {"postgres": postgres_check(state.engine)}
    if state.redis is not None:
        # Redis is a dependency only when fault injection is enabled.
        checks["redis"] = redis_check(state.redis)
    results = await run_checks(checks, state.settings.readiness_timeout_seconds)
    ready = all(results.values())
    body = ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks={name: "ok" if ok else "unavailable" for name, ok in results.items()},
    )
    return JSONResponse(body.model_dump(), status_code=200 if ready else 503)
