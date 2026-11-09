"""Request and response bodies of the public API."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, SecretStr

from northwind_api.models import Role
from northwind_api.sessions import IssuedSession, Principal


class UserOut(BaseModel):
    id: uuid.UUID
    role: Role
    email: str | None


class SessionOut(BaseModel):
    """Returned once when a session is created. The token is not retrievable later."""

    token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105 - a scheme name, not a secret
    expires_at: datetime
    user: UserOut

    @classmethod
    def from_issued(cls, issued: IssuedSession) -> "SessionOut":
        p = issued.principal
        return cls(
            token=issued.token,
            expires_at=p.session_expires_at,
            user=UserOut(id=p.user_id, role=p.role, email=p.email),
        )


class OperatorLoginIn(BaseModel):
    # Length limits bound the work an attacker can force: Argon2 hashes whatever
    # password it is given. 254 is the longest valid email address.
    email: str = Field(min_length=3, max_length=254)
    password: SecretStr = Field(min_length=1, max_length=1024)


class MeOut(BaseModel):
    id: uuid.UUID
    role: Role
    email: str | None
    session_expires_at: datetime

    @classmethod
    def from_principal(cls, p: Principal) -> "MeOut":
        return cls(
            id=p.user_id, role=p.role, email=p.email, session_expires_at=p.session_expires_at
        )
