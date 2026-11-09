"""Session endpoints: demo sessions, operator login, logout and the current user."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Response

from northwind_api import sessions
from northwind_api.auth import CurrentPrincipal
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.schemas import MeOut, OperatorLoginIn, SessionOut
from northwind_api.state import AppState, get_state

router = APIRouter(prefix="/v1", tags=["sessions"])

State = Annotated[AppState, Depends(get_state)]
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {401: {"model": ErrorResponse}}


@router.post("/sessions/demo", status_code=201)
async def create_demo_session(db: DbSession, state: State) -> SessionOut:
    """Creates a new sandbox customer with its own session. No credentials needed.

    Not rate-limited until milestone 10 (see the plan's known gaps).
    """
    issued = await sessions.create_demo_session(db, state.settings.demo_session_ttl_seconds)
    return SessionOut.from_issued(issued)


@router.post("/sessions/operator", status_code=201, responses=_UNAUTHORIZED)
async def login_operator(body: OperatorLoginIn, db: DbSession, state: State) -> SessionOut:
    issued = await sessions.login_operator(
        db,
        body.email,
        body.password.get_secret_value(),
        state.settings.operator_session_ttl_seconds,
    )
    if issued is None:
        raise ApiError(401, "invalid_credentials", "Email or password is incorrect.")
    return SessionOut.from_issued(issued)


@router.delete("/sessions/current", status_code=204, responses=_UNAUTHORIZED)
async def logout(principal: CurrentPrincipal, db: DbSession) -> Response:
    """Revokes the session used for this request; the token stops working at once."""
    await sessions.revoke_session(db, principal.session_id)
    return Response(status_code=204)


@router.get("/me", responses=_UNAUTHORIZED)
async def me(principal: CurrentPrincipal) -> MeOut:
    return MeOut.from_principal(principal)
