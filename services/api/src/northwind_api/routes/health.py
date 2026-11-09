"""Liveness and readiness endpoints, at the root and unversioned (probes, not clients).

Liveness answers "is the process working?" and checks nothing else: if it checked the
database, a database outage would make Kubernetes restart every API pod, which cannot
fix the database and adds a restart storm. Readiness answers "should this instance
receive traffic?" and checks the dependencies needed to serve requests.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from northwind_api.readiness import postgres_check, redis_check, run_checks
from northwind_api.state import AppState, get_state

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
    # A 503 here keeps the readiness shape rather than the error envelope: probes
    # read the status code, and operators read which dependency failed.
    results = await run_checks(
        {"postgres": postgres_check(state.engine), "redis": redis_check(state.redis)},
        state.settings.readiness_timeout_seconds,
    )
    ready = all(results.values())
    body = ReadinessResponse(
        status="ready" if ready else "not_ready",
        checks={name: "ok" if ok else "unavailable" for name, ok in results.items()},
    )
    return JSONResponse(body.model_dump(), status_code=200 if ready else 503)
