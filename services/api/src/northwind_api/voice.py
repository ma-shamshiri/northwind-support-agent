"""Voice calls (milestone E, ADR 0009): grants for the voice worker and LiveKit rooms.

A call starts when the thread's owner asks for one. The API then:

1. issues a voice grant: a random token, stored as its hash, that acts for the same
   user and session on that one thread only, until the call ends or its time runs out
   (never past the session it came from);
2. asks LiveKit, server to server, to dispatch the voice worker to a new room, with the
   grant in the job's metadata;
3. returns the room and a join token to the browser.

The grant never goes into the browser's join token: an access token is a JWT the
client can read, and a dispatch inside it would carry its metadata to the browser.
"""

import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol

from livekit import api
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import LoginSession, User, VoiceGrant
from northwind_api.security import hash_session_token, new_session_token
from northwind_api.sessions import Principal

# The routes a voice grant may call, as (method, path template). Everything else
# answers 403 to it (auth.py), so the grant cannot read other threads, start calls,
# confirm by button or act as the customer anywhere else.
VOICE_ROUTES = frozenset(
    {
        ("POST", "/v1/threads/{thread_id}/messages"),
        ("GET", "/v1/threads/{thread_id}/turns/{turn_id}/events"),
        ("POST", "/v1/threads/{thread_id}/messages/{message_id}/spoken"),
        ("DELETE", "/v1/threads/{thread_id}/voice-grant"),
    }
)


class VoiceRooms(Protocol):
    """The LiveKit server, as the API uses it. Tests pass a fake."""

    @property
    def url(self) -> str: ...

    async def dispatch(self, room: str, metadata: str) -> None:
        """Sends the voice worker to `room` with `metadata` (server to server)."""

    def join_token(self, room: str, identity: str, ttl: timedelta) -> str:
        """A token for the customer's browser to join `room`, and nothing else."""


class LiveKitRooms:
    """`url` is what browsers are given; the API's own calls go to `server_url`, the
    same server by an address the API can reach (they differ in the local cluster)."""

    def __init__(
        self,
        url: str,
        api_key: str,
        api_secret: str,
        agent_name: str,
        server_url: str | None = None,
    ) -> None:
        self.url = url
        own = server_url or url
        self._http_url = own.replace("ws://", "http://", 1).replace("wss://", "https://", 1)
        self._key = api_key
        self._secret = api_secret
        self._agent_name = agent_name

    async def dispatch(self, room: str, metadata: str) -> None:
        async with api.LiveKitAPI(self._http_url, self._key, self._secret) as client:
            await client.agent_dispatch.create_dispatch(
                api.CreateAgentDispatchRequest(
                    agent_name=self._agent_name, room=room, metadata=metadata
                )
            )

    def join_token(self, room: str, identity: str, ttl: timedelta) -> str:
        grants = api.VideoGrants(room_join=True, room=room, can_publish=True, can_subscribe=True)
        return (
            api.AccessToken(self._key, self._secret)
            .with_identity(identity)
            .with_ttl(ttl)
            .with_grants(grants)
            .to_jwt()
        )


@dataclass(frozen=True)
class Call:
    room: str
    grant: str  # the token: exists only here and in the dispatch, never stored
    expires_at: datetime


def room_name(thread_id: uuid.UUID) -> str:
    # A new room per call: a dispatch goes to a fresh room, and an old call's room
    # cannot be rejoined with a new token.
    return f"voice-{thread_id}-{secrets.token_hex(4)}"


async def start_call(
    db: AsyncSession, principal: Principal, thread_id: uuid.UUID, ttl_seconds: int
) -> Call:
    """Revokes the thread's earlier grants and issues a new one: one call at a time."""
    await db.execute(
        update(VoiceGrant)
        .where(VoiceGrant.thread_id == thread_id, VoiceGrant.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    token = new_session_token()
    room = room_name(thread_id)
    expires_at = await db.scalar(
        select(
            func.least(func.now() + timedelta(seconds=ttl_seconds), principal.session_expires_at)
        )
    )
    assert expires_at is not None  # noqa: S101 - least() of two timestamps
    db.add(
        VoiceGrant(
            token_hash=hash_session_token(token),
            session_id=principal.session_id,
            thread_id=thread_id,
            room=room,
            expires_at=expires_at,
        )
    )
    await db.commit()
    return Call(room=room, grant=token, expires_at=expires_at)


def dispatch_metadata(call: Call, thread_id: uuid.UUID) -> str:
    return json.dumps({"grant": call.grant, "thread_id": str(thread_id)})


async def principal_for_grant(db: AsyncSession, token: str) -> Principal | None:
    """The customer a live grant acts for, or None. The grant and the session it came
    from must both be live: logging out or the session expiring ends the call too."""
    row = (
        await db.execute(
            select(
                VoiceGrant.id,
                VoiceGrant.thread_id,
                LoginSession.id,
                LoginSession.expires_at,
                User.id,
                User.role,
                User.email,
                User.backoffice_account_id,
                User.sandbox_scenario,
            )
            .join(LoginSession, VoiceGrant.session_id == LoginSession.id)
            .join(User, LoginSession.user_id == User.id)
            .where(
                VoiceGrant.token_hash == hash_session_token(token),
                VoiceGrant.revoked_at.is_(None),
                VoiceGrant.expires_at > func.now(),
                LoginSession.revoked_at.is_(None),
                LoginSession.expires_at > func.now(),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    grant_id, thread_id, session_id, expires_at, user_id, role, email, account, scenario = row
    return Principal(
        user_id=user_id,
        role=role,
        email=email,
        session_id=session_id,
        session_expires_at=expires_at,
        backoffice_account_id=account,
        scenario=scenario,
        voice_thread_id=thread_id,
        voice_grant_id=grant_id,
    )


async def end_call(db: AsyncSession, grant_id: uuid.UUID) -> None:
    await db.execute(
        update(VoiceGrant)
        .where(VoiceGrant.id == grant_id, VoiceGrant.revoked_at.is_(None))
        .values(revoked_at=func.now())
    )
    await db.commit()


def normalise(text: str) -> str:
    return " ".join(text.split())


def heard_prefix(content: str, spoken: str) -> bool:
    """Whether `spoken` is how the stored reply begins, ignoring spacing: the worker
    reports what played, which can only be the start of what the agent wrote."""
    return normalise(content).startswith(normalise(spoken))
