"""Thread and message endpoints.

Customers create threads and messages; operators may read every thread but not
write (operator actions arrive in milestone 7). Each customer message runs one agent
turn and returns its replies (turns.py); streaming comes in milestone 6.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from northwind_api import threads, turns
from northwind_api.auth import CurrentPrincipal, require_role
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.models import Role
from northwind_api.schemas import (
    MessageCreateIn,
    MessageListOut,
    MessageOut,
    ThreadCreateIn,
    ThreadListOut,
    ThreadOut,
    TurnOut,
)
from northwind_api.sessions import Principal
from northwind_api.state import AppState, get_state

State = Annotated[AppState, Depends(get_state)]

router = APIRouter(prefix="/v1/threads", tags=["threads"])

Customer = Annotated[Principal, Depends(require_role(Role.DEMO_CUSTOMER))]

_ERRORS: dict[int | str, dict[str, Any]] = {
    status: {"model": ErrorResponse} for status in (401, 403, 404)
}


def _thread_not_found() -> ApiError:
    # Also used for threads that exist but belong to someone else: a 403 would
    # confirm that the ID exists.
    return ApiError(404, "not_found", "Thread not found.")


@router.post("", status_code=201, responses=_ERRORS)
async def create_thread(body: ThreadCreateIn, principal: Customer, db: DbSession) -> ThreadOut:
    thread = await threads.create_thread(db, principal, body.title)
    return ThreadOut.model_validate(thread)


@router.get("", responses=_ERRORS)
async def list_threads(
    principal: CurrentPrincipal,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> ThreadListOut:
    """Most recently updated first. Customers see their own threads, operators all."""
    rows = await threads.list_threads(db, principal, limit)
    return ThreadListOut(items=[ThreadOut.model_validate(t) for t in rows])


@router.get("/{thread_id}", responses=_ERRORS)
async def get_thread(thread_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> ThreadOut:
    thread = await threads.get_thread(db, principal, thread_id)
    if thread is None:
        raise _thread_not_found()
    return ThreadOut.model_validate(thread)


@router.get("/{thread_id}/messages", responses=_ERRORS)
async def list_messages(
    thread_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> MessageListOut:
    """Oldest first."""
    rows = await threads.list_messages(db, principal, thread_id, limit)
    if rows is None:
        raise _thread_not_found()
    return MessageListOut(items=[MessageOut.model_validate(m) for m in rows])


@router.post(
    "/{thread_id}/messages",
    status_code=201,
    responses={
        **_ERRORS,
        200: {"model": TurnOut, "description": "Retry: the stored message and replies"},
        409: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def create_message(
    thread_id: uuid.UUID,
    body: MessageCreateIn,
    principal: Customer,
    db: DbSession,
    state: State,
    response: Response,
) -> TurnOut:
    """Stores a customer message and runs one agent turn to answer it (201).

    Safe to retry with the same client_message_id: a retry returns the stored message
    and replies (200) without running the agent again, or 409 `turn_in_progress`
    while the first request is still running.
    """
    if principal.backoffice_account_id is None:
        raise ApiError(
            409, "no_sandbox", "This demo session has no sandbox. Start a new demo session."
        )
    agent = state.agent
    if agent is None or state.knowledge is None:
        raise ApiError(503, "agent_unavailable", "The assistant is not available right now.")
    await turns.expire_abandoned_turns(db, thread_id, state.settings.agent_turn_timeout_seconds)
    try:
        stored = await threads.create_user_message(
            db, principal, thread_id, body.client_message_id, body.content
        )
    except threads.IdempotencyConflictError:
        raise ApiError(
            409,
            "idempotency_conflict",
            "This client_message_id was already used with different content.",
        ) from None
    except threads.TurnInProgressError:
        raise _turn_in_progress() from None
    if stored is None:
        raise _thread_not_found()
    if stored.created:
        ctx = turns.context(state, principal, thread_id)
        result = await turns.run(db, state, agent, ctx, stored.message)
    else:
        result = await turns.view(db, stored.message)
        if result.running:
            raise _turn_in_progress()
        response.status_code = 200
    return TurnOut(
        user_message=MessageOut.model_validate(result.user_message),
        replies=[MessageOut.model_validate(m) for m in result.replies],
    )


def _turn_in_progress() -> ApiError:
    return ApiError(
        409,
        "turn_in_progress",
        "The assistant is still answering a message in this conversation. Retry shortly.",
        headers={"Retry-After": "2"},
    )
