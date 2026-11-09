"""Admin routes (admin scope): scenario templates, sandbox provisioning and reset.

Admin writes take no Idempotency-Key: a retried provisioning creates one spare,
disposable sandbox, and deletion and reset are naturally idempotent.
"""

import uuid

from fastapi import APIRouter, Depends, Response

from northwind_backoffice import sandboxes
from northwind_backoffice.auth import Scope, require_scope
from northwind_backoffice.db import DbSession
from northwind_backoffice.errors import ApiError, ErrorResponse
from northwind_backoffice.scenarios import DESCRIPTIONS
from northwind_backoffice.schemas import ProvisionSandboxRequest, SandboxOut, ScenarioOut


def _admin_router() -> APIRouter:
    return APIRouter(
        prefix="/v1/admin",
        tags=["admin"],
        dependencies=[Depends(require_scope(Scope.ADMIN))],
        responses={401: {"model": ErrorResponse}, 403: {"model": ErrorResponse}},
    )


router = _admin_router()
# Mounted only when BACKOFFICE_ADMIN_RESET_ENABLED is true (see main.py).
reset_router = _admin_router()


@router.get("/scenarios", name="admin.scenarios")
async def list_scenarios() -> list[ScenarioOut]:
    return [ScenarioOut(name=name, description=text) for name, text in DESCRIPTIONS.items()]


@router.post("/sandboxes", name="admin.sandboxes.create", status_code=201)
async def provision_sandbox(db: DbSession, body: ProvisionSandboxRequest) -> SandboxOut:
    account_id = await sandboxes.provision(db, body.scenario)
    return SandboxOut(account_id=account_id, scenario=body.scenario)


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
