"""Admin routes: scenario templates and sandboxes (admin or provisioner scope), and
reset (admin scope only).

Admin writes take no Idempotency-Key: a retried provisioning creates one spare,
disposable sandbox, and deletion and reset are naturally idempotent.
"""

import uuid
from collections.abc import Awaitable, Callable
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Response

from northwind_backoffice import sandboxes
from northwind_backoffice.auth import Scope, admin_scope, sandbox_scope
from northwind_backoffice.db import DbSession
from northwind_backoffice.errors import ApiError, ErrorResponse
from northwind_backoffice.scenarios import DESCRIPTIONS, RANDOM_CHOICE
from northwind_backoffice.schemas import (
    ProvisionSandboxRequest,
    SandboxListItem,
    SandboxOut,
    ScenarioOut,
)


def admin_router(
    scope: Callable[[Scope], Awaitable[None]] = admin_scope,
) -> APIRouter:
    return APIRouter(
        prefix="/v1/admin",
        tags=["admin"],
        dependencies=[Depends(scope)],
        responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
    )


# The provisioner token (held by the API) may manage sandboxes; reset and faults
# (routes/faults.py) stay admin-only.
router = admin_router(sandbox_scope)
# Mounted only when BACKOFFICE_ADMIN_RESET_ENABLED is true (see main.py).
reset_router = admin_router()


@router.get("/scenarios", name="admin.scenarios")
async def list_scenarios() -> list[ScenarioOut]:
    return [
        ScenarioOut(name=name, description=text, random_choice=name in RANDOM_CHOICE)
        for name, text in DESCRIPTIONS.items()
    ]


@router.post("/sandboxes", name="admin.sandboxes.create", status_code=201)
async def provision_sandbox(db: DbSession, body: ProvisionSandboxRequest) -> SandboxOut:
    account_id = await sandboxes.provision(db, body.scenario)
    return SandboxOut(account_id=account_id, scenario=body.scenario)


@router.get("/sandboxes", name="admin.sandboxes.list")
async def list_sandboxes(
    db: DbSession,
    created_before: Annotated[datetime, Query(description="Only sandboxes created earlier.")],
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> list[SandboxListItem]:
    """Old sandboxes, oldest first, for the API's cleanup of orphaned sandboxes."""
    if created_before.tzinfo is None:
        raise ApiError(422, "validation_error", "created_before needs a time zone.")
    found = await sandboxes.list_sandboxes(db, created_before, limit)
    return [
        SandboxListItem(account_id=account, scenario=scenario, created_at=created)
        for account, scenario, created in found
    ]


@router.delete(
    "/sandboxes/{account_id}",
    name="admin.sandboxes.delete",
    status_code=204,
    responses={404: {"model": ErrorResponse}},
)
async def delete_sandbox(db: DbSession, account_id: uuid.UUID) -> Response:
    if not await sandboxes.delete_sandbox(db, account_id):
        raise ApiError(404, "account_not_found", "No sandbox account with this ID.")
    return Response(status_code=204)


@reset_router.post("/reset", name="admin.reset", status_code=204)
async def reset(db: DbSession) -> Response:
    """Deletes every sandbox; the plan catalogue stays."""
    await sandboxes.reset(db)
    return Response(status_code=204)
