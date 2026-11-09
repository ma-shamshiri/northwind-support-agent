"""Fault-injection control routes (admin scope).

Mounted only when BACKOFFICE_FAULT_INJECTION_ENABLED is true; otherwise every path
here returns 404. Rules are named by the caller, so PUT is idempotent and needs no
Idempotency-Key.
"""

from typing import Annotated

from fastapi import Path, Request, Response

from northwind_backoffice.errors import ApiError, ErrorResponse
from northwind_backoffice.faults import NAME_PATTERN, FaultInjector, FaultRule, FaultRuleOut
from northwind_backoffice.routes.admin import admin_router
from northwind_backoffice.state import get_state

router = admin_router()

RuleName = Annotated[str, Path(pattern=NAME_PATTERN, description="Caller-chosen rule name.")]


def _faults(request: Request) -> FaultInjector:
    faults = get_state(request).faults
    if faults is None:  # unreachable: this router is mounted only when enabled
        raise ApiError(404, "not_found", "Not Found")
    return faults


@router.get("/faults", name="admin.faults.list")
async def list_faults(request: Request) -> list[FaultRuleOut]:
    return await _faults(request).list_rules()


@router.put("/faults/{name}", name="admin.faults.put")
async def put_fault(request: Request, name: RuleName, rule: FaultRule) -> FaultRuleOut:
    """Creates or replaces the rule and resets its counters."""
    return await _faults(request).put_rule(name, rule)


@router.delete(
    "/faults/{name}",
    name="admin.faults.delete",
    status_code=204,
    responses={404: {"model": ErrorResponse}},
)
async def delete_fault(request: Request, name: RuleName) -> Response:
    if not await _faults(request).delete_rule(name):
        raise ApiError(404, "fault_rule_not_found", "No fault rule with this name.")
    return Response(status_code=204)


@router.delete("/faults", name="admin.faults.clear", status_code=204)
async def clear_faults(request: Request) -> Response:
    await _faults(request).clear_rules()
    return Response(status_code=204)
