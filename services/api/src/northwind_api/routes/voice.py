"""Voice calls (milestone E, ADR 0009).

The customer starts a call on one of their threads; the voice worker, holding the
call's grant, reports what was spoken of each reply and ends the call. The worker
posts the customer's words through the ordinary message route (threads.py), so voice
turns get every rule and limit a typed turn gets.
"""

import uuid
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import select

from northwind_api import threads, voice
from northwind_api.auth import require_role
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.models import Message, MessageRole, Role
from northwind_api.schemas import MessageOut, SpokenIn, VoiceCallOut
from northwind_api.sessions import Principal
from northwind_api.state import AppState, get_state

State = Annotated[AppState, Depends(get_state)]
Customer = Annotated[Principal, Depends(require_role(Role.DEMO_CUSTOMER))]

router = APIRouter(prefix="/v1/threads", tags=["voice"])

_ERRORS: dict[int | str, dict[str, object]] = {
    401: {"model": ErrorResponse},
    403: {"model": ErrorResponse},
    404: {"model": ErrorResponse},
}


def _not_found() -> ApiError:
    return ApiError(404, "not_found", "Thread not found.")


def _voice_only(principal: Principal) -> uuid.UUID:
    """The caller's grant: these routes are the voice worker's, never the browser's."""
    if principal.voice_grant_id is None:
        raise ApiError(403, "forbidden", "Only the voice worker may report on a call.")
    return principal.voice_grant_id


@router.post(
    "/{thread_id}/voice-calls",
    status_code=201,
    response_model=VoiceCallOut,
    responses={**_ERRORS, 503: {"model": ErrorResponse}},
)
async def start_call(
    thread_id: uuid.UUID, principal: Customer, db: DbSession, state: State
) -> VoiceCallOut:
    """Starts a voice call on this thread: a new room, the worker dispatched to it
    with the call's grant, and a token for the browser to join. Ends any earlier call
    of the thread."""
    if principal.voice_grant_id is not None:  # unreachable: auth.py limits grants
        raise ApiError(403, "forbidden", "A call cannot start another call.")
    rooms = state.voice_rooms
    if rooms is None:
        raise ApiError(503, "voice_unavailable", "Voice calls are not available right now.")
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _not_found()
    ttl = state.settings.voice_grant_ttl_seconds
    call = await voice.start_call(db, principal, thread_id, ttl)
    try:
        await rooms.dispatch(call.room, voice.dispatch_metadata(call, thread_id))
    except Exception as exc:
        raise ApiError(
            503, "voice_unavailable", "Voice calls are not available right now."
        ) from exc
    token = rooms.join_token(call.room, f"customer-{principal.user_id}", timedelta(seconds=ttl))
    return VoiceCallOut(room=call.room, url=rooms.url, token=token, expires_at=call.expires_at)


@router.delete("/{thread_id}/voice-grant", status_code=204, responses=_ERRORS)
async def end_call(thread_id: uuid.UUID, principal: Customer, db: DbSession) -> Response:
    """Ends the call: the worker's grant stops working (worker only)."""
    await voice.end_call(db, _voice_only(principal))
    return Response(status_code=204)


@router.post(
    "/{thread_id}/messages/{message_id}/spoken",
    response_model=MessageOut,
    responses={**_ERRORS, 422: {"model": ErrorResponse}},
)
async def report_spoken(
    thread_id: uuid.UUID,
    message_id: uuid.UUID,
    body: SpokenIn,
    principal: Customer,
    db: DbSession,
) -> MessageOut:
    """Records what the customer heard of a spoken reply (worker only).

    The heard text must be how the stored reply begins: playback can stop early, never
    say something else. A later report replaces an earlier one, so a retry is safe.
    """
    _voice_only(principal)
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _not_found()
    message = await db.scalar(
        select(Message).where(
            Message.id == message_id,
            Message.thread_id == thread_id,
            Message.role == MessageRole.ASSISTANT,
            Message.channel == "voice",
        )
    )
    if message is None:
        raise ApiError(404, "not_found", "Spoken reply not found.")
    if not voice.heard_prefix(message.content, body.spoken):
        raise ApiError(
            422, "not_spoken_text", "The spoken text is not the start of the stored reply."
        )
    message.spoken_content = voice.normalise(body.spoken)
    message.interrupted = body.interrupted
    await db.commit()
    return MessageOut.model_validate(message)
