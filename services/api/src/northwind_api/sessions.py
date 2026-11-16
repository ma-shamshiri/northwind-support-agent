"""Data access for users and login sessions.

Expiry is computed and compared in SQL (`now()`), so only the database clock matters.
"""

import asyncio
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import LoginSession, Role, User
from northwind_api.security import (
    burn_password_check,
    hash_password,
    hash_session_token,
    new_session_token,
    password_needs_rehash,
    verify_password,
)


@dataclass(frozen=True)
class Principal:
    """Who is making the request. Always derived from the server-side session."""

    user_id: uuid.UUID
    role: Role
    email: str | None
    session_id: uuid.UUID
    session_expires_at: datetime
    # The demo customer's backoffice sandbox; None for operators and for demo users
    # created before M5.
    backoffice_account_id: uuid.UUID | None
    scenario: str | None
    # Set when the caller is the voice worker acting for this customer through a voice
    # grant (voice.py): the one thread it may use, and the grant to end with the call.
    voice_thread_id: uuid.UUID | None = None
    voice_grant_id: uuid.UUID | None = None

    @property
    def channel(self) -> str:
        """How this caller's messages are exchanged: from the credential, never the
        request."""
        return "voice" if self.voice_thread_id is not None else "text"


@dataclass(frozen=True)
class IssuedSession:
    """A new session. `token` exists only here and in the response; it is never stored."""

    token: str
    principal: Principal


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def _issue_session(db: AsyncSession, user: User, ttl_seconds: int) -> IssuedSession:
    token = new_session_token()
    session = LoginSession(
        user_id=user.id,
        token_hash=hash_session_token(token),
        expires_at=func.now() + timedelta(seconds=ttl_seconds),
    )
    db.add(session)
    await db.flush()
    # Loads expires_at as computed by the database.
    await db.refresh(session)
    await db.commit()
    return IssuedSession(
        token=token,
        principal=Principal(
            user_id=user.id,
            role=user.role,
            email=user.email,
            session_id=session.id,
            session_expires_at=session.expires_at,
            backoffice_account_id=user.backoffice_account_id,
            scenario=user.sandbox_scenario,
        ),
    )


async def create_demo_session(
    db: AsyncSession, ttl_seconds: int, backoffice_account_id: uuid.UUID, scenario: str
) -> IssuedSession:
    """Creates a demo customer for an already provisioned sandbox, and a session for
    it, in one transaction."""
    user = User(
        role=Role.DEMO_CUSTOMER,
        backoffice_account_id=backoffice_account_id,
        sandbox_scenario=scenario,
    )
    db.add(user)
    await db.flush()
    return await _issue_session(db, user, ttl_seconds)


async def login_operator(
    db: AsyncSession, email: str, password: str, ttl_seconds: int
) -> IssuedSession | None:
    """Returns None for an unknown email or a wrong password, indistinguishably."""
    user = await db.scalar(
        select(User).where(User.email == normalize_email(email), User.role == Role.OPERATOR)
    )
    # Argon2 takes tens of milliseconds of CPU; a worker thread keeps the event
    # loop free for other requests meanwhile.
    if user is None or user.password_hash is None:
        await asyncio.to_thread(burn_password_check, password)
        return None
    if not await asyncio.to_thread(verify_password, user.password_hash, password):
        return None
    if password_needs_rehash(user.password_hash):
        user.password_hash = await asyncio.to_thread(hash_password, password)
    return await _issue_session(db, user, ttl_seconds)


async def principal_for_token(db: AsyncSession, token: str) -> Principal | None:
    """The principal for a live session, or None if the token is unknown, expired or
    revoked. One indexed lookup on the token hash, joined to the user for the role."""
    row = (
        await db.execute(
            select(
                LoginSession.id,
                LoginSession.expires_at,
                User.id,
                User.role,
                User.email,
                User.backoffice_account_id,
                User.sandbox_scenario,
            )
            .join(User, LoginSession.user_id == User.id)
            .where(
                LoginSession.token_hash == hash_session_token(token),
                LoginSession.revoked_at.is_(None),
                LoginSession.expires_at > func.now(),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    session_id, expires_at, user_id, role, email, account_id, scenario = row
    return Principal(
        user_id=user_id,
        role=role,
        email=email,
        session_id=session_id,
        session_expires_at=expires_at,
        backoffice_account_id=account_id,
        scenario=scenario,
    )


async def revoke_session(db: AsyncSession, session_id: uuid.UUID) -> None:
    await db.execute(
        update(LoginSession)
        .where(LoginSession.id == session_id, LoginSession.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    await db.commit()


async def create_operator(db: AsyncSession, email: str, password_hash: str) -> User:
    """Raises IntegrityError if an account with this email already exists."""
    user = User(role=Role.OPERATOR, email=normalize_email(email), password_hash=password_hash)
    db.add(user)
    await db.commit()
    return user


async def replace_operator_password(db: AsyncSession, email: str, password_hash: str) -> bool:
    """Sets a new password for an existing operator and revokes their open sessions, so
    the old password's sessions stop working at once. False if there is no such
    operator."""
    user_id = await db.scalar(
        update(User)
        .where(User.email == normalize_email(email), User.role == Role.OPERATOR)
        .values(password_hash=password_hash)
        .returning(User.id)
    )
    if user_id is None:
        await db.rollback()
        return False
    await db.execute(
        update(LoginSession)
        .where(LoginSession.user_id == user_id, LoginSession.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    await db.commit()
    return True
