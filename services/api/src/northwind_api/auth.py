"""Request authentication (who is calling) and role checks (what they may do).

Clients send `Authorization: Bearer <token>`. The token is never logged; only its
hash is used to look up the session.
"""

from collections.abc import Awaitable, Callable
from typing import Annotated

from fastapi import Depends, Request
from fastapi.routing import APIRoute
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from northwind_api.db import DbSession
from northwind_api.errors import ApiError
from northwind_api.models import Role
from northwind_api.sessions import Principal, principal_for_token
from northwind_api.voice import VOICE_ROUTES, principal_for_grant

# auto_error=False so a missing header produces our own 401 in the standard error
# format. Declaring the scheme also adds the "Authorize" button to /docs.
_bearer = HTTPBearer(auto_error=False)


def unauthorized() -> ApiError:
    # Same response for a missing, malformed, unknown, expired or revoked token, so
    # a caller learns nothing about which tokens once existed.
    return ApiError(
        401,
        "unauthorized",
        "A valid session token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _current_principal(
    db: DbSession,
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    if credentials is None or not credentials.credentials:
        raise unauthorized()
    principal = await principal_for_token(db, credentials.credentials)
    if principal is None:
        principal = await principal_for_grant(db, credentials.credentials)
        if principal is None:
            raise unauthorized()
        _check_voice_scope(principal, request)
    return principal


def _check_voice_scope(principal: Principal, request: Request) -> None:
    """A voice grant may call the voice routes of its own thread only (ADR 0009)."""
    route = request.scope.get("route")
    path = route.path if isinstance(route, APIRoute) else None
    thread = request.path_params.get("thread_id")
    if (request.method, path) not in VOICE_ROUTES or thread != str(principal.voice_thread_id):
        raise ApiError(403, "forbidden", "A voice grant cannot be used for this request.")


CurrentPrincipal = Annotated[Principal, Depends(_current_principal)]


def ensure_role(principal: Principal, allowed: frozenset[Role]) -> None:
    if principal.role not in allowed:
        names = ", ".join(sorted(allowed))
        raise ApiError(403, "forbidden", f"This action requires the role: {names}.")


def require_role(*roles: Role) -> Callable[[Principal], Awaitable[Principal]]:
    """Dependency: the authenticated principal, if it has one of `roles` (else 403)."""
    allowed = frozenset(roles)

    async def dependency(principal: CurrentPrincipal) -> Principal:
        ensure_role(principal, allowed)
        return principal

    return dependency
