"""Service-to-service authentication with two bearer tokens and disjoint scopes.

- agent: the business routes the agent's tools call.
- admin: sandbox provisioning, data reset and fault-injection control.

Neither scope includes the other, so a leaked agent token cannot reset data or
switch faults, and the admin token is never needed on the agent's path.
"""

import hashlib
import hmac
from collections.abc import Awaitable, Callable
from enum import StrEnum
from typing import Annotated

from fastapi import Depends, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import SecretStr

from northwind_backoffice.errors import ApiError
from northwind_backoffice.state import get_state


class Scope(StrEnum):
    AGENT = "agent"
    ADMIN = "admin"


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


class TokenVerifier:
    """Maps a presented token to its scope without leaking timing information.

    Both sides are hashed first, so `compare_digest` always compares 32 bytes and the
    time taken does not depend on the token's length. Both comparisons always run,
    so the time taken does not reveal which token (if any) matched.
    """

    def __init__(self, agent_token: SecretStr, admin_token: SecretStr) -> None:
        self._agent = _digest(agent_token.get_secret_value())
        self._admin = _digest(admin_token.get_secret_value())

    def scope_for(self, token: str) -> Scope | None:
        presented = _digest(token)
        is_agent = hmac.compare_digest(presented, self._agent)
        is_admin = hmac.compare_digest(presented, self._admin)
        if is_agent:
            return Scope.AGENT
        if is_admin:
            return Scope.ADMIN
        return None


# auto_error=False so a missing header produces our own 401 in the standard format.
_bearer = HTTPBearer(auto_error=False)


def _unauthorized() -> ApiError:
    return ApiError(
        401,
        "unauthorized",
        "A valid service token is required.",
        headers={"WWW-Authenticate": "Bearer"},
    )


async def _token_scope(
    request: Request,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Scope:
    if credentials is None or not credentials.credentials:
        raise _unauthorized()
    scope = get_state(request).tokens.scope_for(credentials.credentials)
    if scope is None:
        raise _unauthorized()
    return scope


def require_scope(required: Scope) -> Callable[[Scope], Awaitable[None]]:
    """Router dependency: 401 without a known token, 403 with the other scope's token."""

    async def dependency(scope: Annotated[Scope, Depends(_token_scope)]) -> None:
        if scope != required:
            raise ApiError(403, "forbidden", f"This route requires the {required} scope.")

    return dependency


# Shared instances: FastAPI caches a dependency's result per request by identity, so
# using the same object in a router and in another dependency runs the check once.
agent_scope = require_scope(Scope.AGENT)
admin_scope = require_scope(Scope.ADMIN)
