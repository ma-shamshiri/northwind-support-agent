"""Thread and message endpoints.

Customers create threads and messages; operators may read every thread but not
write (operator actions arrive in milestone 7). Messages are only stored here: the
agent's reply comes in milestones 5 and 6.
"""

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from northwind_api import threads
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
)
from northwind_api.sessions import Principal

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
        200: {"model": MessageOut, "description": "Retry: the original message"},
        409: {"model": ErrorResponse},
    },
)
async def create_message(
    thread_id: uuid.UUID,
    body: MessageCreateIn,
    principal: Customer,
    db: DbSession,
    response: Response,
) -> MessageOut:
    """Stores a customer message. Safe to retry with the same client_message_id:
    the first call returns 201, later ones return 200 with the same message."""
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
    if stored is None:
        raise _thread_not_found()
    if not stored.created:
        response.status_code = 200
    return MessageOut.model_validate(stored.message)
