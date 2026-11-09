"""Service-to-service authentication with three bearer tokens and separate scopes.

- agent: the business routes the agent's tools call.
- provisioner: listing scenarios, creating and deleting sandboxes. The API holds this
  token to give each demo session its own sandbox account.
- admin: everything the provisioner may do, plus data reset and fault-injection control.

No scope includes the agent's routes or vice versa, so a leaked agent token cannot
create sandboxes, reset data or switch faults. The API never holds the admin token:
a leaked provisioner token can create and delete sandboxes but cannot wipe all data
or switch faults.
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
    PROVISIONER = "provisioner"
    ADMIN = "admin"


def _digest(token: str) -> bytes:
    return hashlib.sha256(token.encode()).digest()


class TokenVerifier:
    """Maps a presented token to its scope without leaking timing information.

    Both sides are hashed first, so `compare_digest` always compares 32 bytes and the
    time taken does not depend on the token's length. Every comparison always runs,
    so the time taken does not reveal which token (if any) matched.
    """

    def __init__(
        self, agent_token: SecretStr, admin_token: SecretStr, provisioner_token: SecretStr
    ) -> None:
        self._digests = (
            (Scope.AGENT, _digest(agent_token.get_secret_value())),
            (Scope.ADMIN, _digest(admin_token.get_secret_value())),
            (Scope.PROVISIONER, _digest(provisioner_token.get_secret_value())),
        )

    def scope_for(self, token: str) -> Scope | None:
        presented = _digest(token)
        # A list, not a generator with any(): short-circuiting would make the time
        # depend on which token matched.
        matches = [
            scope for scope, digest in self._digests if hmac.compare_digest(presented, digest)
        ]
        return matches[0] if matches else None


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


def require_scope(*allowed: Scope) -> Callable[[Scope], Awaitable[None]]:
    """Router dependency: 401 without a known token, 403 with a token of another scope."""
    names = " or ".join(allowed)

    async def dependency(scope: Annotated[Scope, Depends(_token_scope)]) -> None:
        if scope not in allowed:
            raise ApiError(403, "forbidden", f"This route requires the {names} scope.")

    return dependency


# Shared instances: FastAPI caches a dependency's result per request by identity, so
# using the same object in a router and in another dependency runs the check once.
agent_scope = require_scope(Scope.AGENT)
admin_scope = require_scope(Scope.ADMIN)
sandbox_scope = require_scope(Scope.ADMIN, Scope.PROVISIONER)
