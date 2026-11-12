"""Session endpoints: demo sessions, operator login, logout and the current user."""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request, Response

from northwind_api import sessions
from northwind_api.auth import CurrentPrincipal
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.limits import RateLimitedError, client_ip, rate_limited
from northwind_api.sandboxes import BackofficeUnavailableError, UnknownScenarioError
from northwind_api.schemas import DemoSessionIn, MeOut, OperatorLoginIn, SessionOut
from northwind_api.state import AppState, get_state

router = APIRouter(prefix="/v1", tags=["sessions"])

State = Annotated[AppState, Depends(get_state)]
_UNAUTHORIZED: dict[int | str, dict[str, Any]] = {401: {"model": ErrorResponse}}


@router.post(
    "/sessions/demo",
    status_code=201,
    responses={
        422: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def create_demo_session(
    db: DbSession, state: State, request: Request, body: DemoSessionIn | None = None
) -> SessionOut:
    """Creates a demo customer backed by its own backoffice sandbox, and a session.

    The sandbox is provisioned first: if the backoffice is unavailable, nothing is
    written and the response is 503. If storing the user then fails, the sandbox is
    deleted again (best effort). No credentials needed, so it is rate-limited per
    client IP (429 with Retry-After): each session costs a sandbox.
    """
    try:
        await state.limits.demo_session(client_ip(request))
    except RateLimitedError as exc:
        raise rate_limited(exc) from None
    try:
        scenario = await state.sandboxes.choose(body.scenario if body else None)
        account_id = await state.sandboxes.provision(scenario)
    except UnknownScenarioError as exc:
        raise ApiError(
            422, "unknown_scenario", f"Unknown scenario. Choose one of: {', '.join(exc.known)}."
        ) from exc
    except BackofficeUnavailableError as exc:
        raise ApiError(
            503,
            "backoffice_unavailable",
            "The demo environment is temporarily unavailable. Please try again shortly.",
        ) from exc
    try:
        issued = await sessions.create_demo_session(
            db, state.settings.demo_session_ttl_seconds, account_id, scenario
        )
    except Exception:
        # Not on cancellation: a cancelled request may leave a sandbox behind, which
        # the worker's orphaned-sandbox job collects (northwind_api.retention).
        await state.sandboxes.delete(account_id)
        raise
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
