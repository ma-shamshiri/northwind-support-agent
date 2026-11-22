"""Thread, message and action request endpoints.

Customers create threads and messages; operators may read every thread but not
write here (their decisions have routes of their own, routes/operator.py). Each
customer message runs one agent turn (turns.py, runner.py), answered with its replies
or with its event stream. Customers confirm or decline the action requests the agent
proposed with the buttons below; a confirmed request runs in a background turn of
the thread (runner.py), announced on the thread's event stream.
"""

import asyncio
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Header, Query, Request, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from agent_core.context import ModelCallRefusedError
from northwind_api import actions, threads, turns
from northwind_api.action_service import ActionService, Confirmation
from northwind_api.actions import READY
from northwind_api.auth import CurrentPrincipal, require_role
from northwind_api.db import DbSession
from northwind_api.errors import ApiError, ErrorResponse
from northwind_api.limits import RateLimitedError, client_ip, rate_limited, refused
from northwind_api.models import ActionRequest, Role, TurnStatus
from northwind_api.runner import ShuttingDownError, TurnRunner
from northwind_api.schemas import (
    ActionRequestListOut,
    ActionRequestOut,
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
from northwind_api.turn_events import (
    DEFAULT_TIMINGS,
    ReaderTimings,
    follow,
    follow_thread,
    valid_last_event_id,
)
from northwind_observability.metrics import count_open_stream

State = Annotated[AppState, Depends(get_state)]
# Sent by a client resuming an event stream: the ID of the last event it received.
LastEventId = Annotated[str | None, Header(alias="Last-Event-ID")]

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


_EVENT_STREAM = {"text/event-stream": {"schema": {"type": "string"}}}


@router.post(
    "/{thread_id}/messages",
    status_code=201,
    response_model=TurnOut,
    responses={
        **_ERRORS,
        200: {
            "model": TurnOut,
            "description": "Retry: the stored message and replies",
            "content": _EVENT_STREAM,
        },
        201: {"content": _EVENT_STREAM},
        409: {"model": ErrorResponse},
        429: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)
async def create_message(
    thread_id: uuid.UUID,
    body: MessageCreateIn,
    principal: Customer,
    db: DbSession,
    state: State,
    request: Request,
    response: Response,
    last_event_id: LastEventId = None,
) -> TurnOut | StreamingResponse:
    """Stores a customer message and runs one agent turn to answer it (201).

    With `Accept: text/event-stream` the response is the turn's event stream
    (turn_events.py); otherwise it waits for the turn and returns the replies.

    Safe to retry with the same client_message_id: the agent never runs again. A
    retry streaming events follows the original turn, live or finished, from
    `Last-Event-ID` if given (200). A retry without streaming returns the stored
    message and replies (200), or 409 `turn_in_progress` while the turn still runs.
    """
    if principal.backoffice_account_id is None:
        raise ApiError(
            409, "no_sandbox", "This demo session has no sandbox. Start a new demo session."
        )
    runner = state.runner
    if runner is None or state.knowledge is None:
        raise ApiError(503, "agent_unavailable", "The assistant is not available right now.")
    if runner.draining:
        raise _shutting_down()
    ip = client_ip(request)
    try:
        # Before anything is stored: a refused message leaves no trace to retry.
        await state.limits.message(principal.session_id)
        await state.limits.check_spending()
        await state.limits.check_tokens(principal.session_id, ip)
    except RateLimitedError as exc:
        raise rate_limited(exc) from None
    except ModelCallRefusedError as exc:
        raise refused(exc) from None
    streaming = "text/event-stream" in request.headers.get("accept", "")
    try:
        stored = await threads.create_user_message(
            db,
            principal,
            thread_id,
            body.client_message_id,
            body.content,
            lease_owner=runner.owner,
            lease_seconds=runner.lease_seconds,
        )
    except threads.IdempotencyConflictError:
        raise ApiError(
            409,
            "idempotency_conflict",
            "This client_message_id was already used with different content.",
        ) from None
    except threads.TurnInProgressError:
        running = await threads.running_turn_id(db, thread_id)
        if running is not None:
            # A turn whose process died would otherwise block the thread.
            await runner.take_over_if_expired(running)
        raise _turn_in_progress(running) from None
    if stored is None:
        raise _thread_not_found()
    if stored.created and stored.turn_id is not None:
        ctx = turns.context(state, principal, thread_id, ip)
        try:
            task = await runner.start(stored.turn_id, ctx, stored.message)
        except ShuttingDownError:
            # Stored just as shutdown began: the lease runs out and a retry of this
            # message, on another process, takes the turn over.
            raise _shutting_down() from None
        if streaming:
            return _event_stream(state, stored.turn_id, None, status_code=201)
        # Shielded: a client that disconnects cancels this request, not the turn.
        result = await asyncio.shield(task)
    else:
        result = await turns.view(db, stored.message)
        if result.running and result.turn_id is not None:
            await runner.take_over_if_expired(result.turn_id)
        if streaming and result.turn_id is not None:
            return _event_stream(
                state, result.turn_id, valid_last_event_id(last_event_id), status_code=200
            )
        # Read again: an abandoned takeover may have just finished the turn.
        result = await turns.view(db, stored.message)
        if result.running:
            raise _turn_in_progress(result.turn_id)
        response.status_code = 200
    return TurnOut(
        user_message=MessageOut.model_validate(result.user_message),
        replies=[MessageOut.model_validate(m) for m in result.replies],
        turn_id=result.turn_id,
    )


@router.get(
    "/{thread_id}/turns/{turn_id}/events",
    response_class=StreamingResponse,
    responses={**_ERRORS, 200: {"content": _EVENT_STREAM, "description": "Server-Sent Events"}},
)
async def turn_events(
    thread_id: uuid.UUID,
    turn_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    state: State,
    last_event_id: LastEventId = None,
) -> StreamingResponse:
    """The turn's events after `Last-Event-ID` (all of them without it), until the
    turn ends. Visible to the thread's customer and to operators; anyone else gets
    404, as for a turn that does not exist."""
    turn = await threads.get_turn(db, principal, thread_id, turn_id)
    if turn is None:
        raise ApiError(404, "not_found", "Turn not found.")
    if turn.status == TurnStatus.RUNNING and state.runner is not None:
        # Only after the visibility check: a stranger's request never moves a turn.
        await state.runner.take_over_if_expired(turn.id)
    return _event_stream(state, turn.id, valid_last_event_id(last_event_id))


def _event_stream(
    state: AppState, turn_id: uuid.UUID, last_event_id: str | None, status_code: int = 200
) -> StreamingResponse:
    """Callers have checked that the principal may see the turn."""
    runner = state.runner
    timings = DEFAULT_TIMINGS
    on_idle = None
    if runner is not None:
        # A reader waiting on a dead process's turn takes it over once the lease has
        # run out: it checks at least twice per lease time.
        timings = ReaderTimings(
            ping_seconds=min(DEFAULT_TIMINGS.ping_seconds, runner.lease_seconds / 2)
        )

        async def on_idle() -> bool:
            return await runner.take_over_if_expired(turn_id)

    return StreamingResponse(
        count_open_stream(
            "turn",
            follow(
                state.turn_events, state.session_factory, turn_id, last_event_id, timings, on_idle
            ),
        ),
        status_code=status_code,
        media_type="text/event-stream",
        # No caching, and no buffering by proxies such as nginx: events must arrive
        # as they happen.
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


def _shutting_down() -> ApiError:
    return ApiError(
        503,
        "shutting_down",
        "This server is restarting. Retry in a moment.",
        headers={"Retry-After": "2"},
    )


def _turn_in_progress(turn_id: uuid.UUID | None) -> ApiError:
    return ApiError(
        409,
        "turn_in_progress",
        "The assistant is still answering a message in this conversation. Retry shortly.",
        headers={"Retry-After": "2"},
        details=[{"turn_id": str(turn_id)}] if turn_id is not None else None,
    )


# --- Action requests ------------------------------------------------------------------


@router.get("/{thread_id}/action-requests", responses=_ERRORS)
async def list_action_requests(
    thread_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, state: State
) -> ActionRequestListOut:
    """The thread's action requests, oldest first, with their current status."""
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _thread_not_found()
    expired = await actions.expire_overdue(db, thread_id=thread_id)
    await db.commit()
    for request in expired:
        await state.turn_events.publish_thread(
            thread_id, "messages.changed", action_request_id=str(request.id), status="expired"
        )
    rows = await db.scalars(
        select(ActionRequest)
        .where(ActionRequest.thread_id == thread_id)
        .order_by(ActionRequest.created_at, ActionRequest.id)
    )
    return ActionRequestListOut(items=[ActionRequestOut.model_validate(r) for r in rows])


def _actions(state: AppState) -> tuple[ActionService, TurnRunner]:
    if state.actions is None or state.runner is None:
        raise ApiError(503, "agent_unavailable", "The assistant is not available right now.")
    return state.actions, state.runner


_REFUSED = {
    "not_found": (404, "Action request not found."),
    "same_turn": (409, "This request cannot be confirmed in the message that proposed it."),
    "proposal_not_finished": (409, "The proposal is still being written. Retry shortly."),
    "not_waiting": (409, "This request is no longer waiting for your answer."),
}


async def _answered(
    state: AppState,
    service: ActionService,
    runner: TurnRunner,
    thread_id: uuid.UUID,
    confirmation: Confirmation,
) -> ActionRequestOut:
    if confirmation.refused is not None:
        status, message = _REFUSED[confirmation.refused]
        code = "not_found" if status == 404 else f"action_request_{confirmation.refused}"
        raise ApiError(status, code, message)
    request = confirmation.request
    assert request is not None  # noqa: S101 - set when not refused
    if confirmation.changed:
        if request.status in READY:
            # Runs now, or when the thread's running turn ends (runner.kick).
            await runner.start_action(thread_id, request.id)
        else:
            await service.report(request)
            await state.turn_events.publish_thread(
                thread_id,
                "messages.changed",
                action_request_id=str(request.id),
                status=request.status.value,
            )
    return ActionRequestOut.model_validate(request)


@router.post(
    "/{thread_id}/action-requests/{request_id}/confirm",
    responses={**_ERRORS, 409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
async def confirm_action_request(
    thread_id: uuid.UUID,
    request_id: uuid.UUID,
    principal: Customer,
    db: DbSession,
    state: State,
) -> ActionRequestOut:
    """The customer's Confirm button. The request runs in a background turn of the
    thread, or waits for an operator when policy requires (status pending_approval).
    Only the thread's customer may confirm, and only after the turn that proposed the
    request has finished. Repeating it changes nothing."""
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _thread_not_found()
    service, runner = _actions(state)
    confirmation = await service.confirm(
        request_id,
        thread_id=thread_id,
        confirming_turn_id=None,
        ctx=turns.context(state, principal, thread_id),
    )
    return await _answered(state, service, runner, thread_id, confirmation)


@router.post(
    "/{thread_id}/action-requests/{request_id}/decline",
    responses={**_ERRORS, 409: {"model": ErrorResponse}, 503: {"model": ErrorResponse}},
)
async def decline_action_request(
    thread_id: uuid.UUID,
    request_id: uuid.UUID,
    principal: Customer,
    db: DbSession,
    state: State,
) -> ActionRequestOut:
    """The customer's Decline button: nothing happens, and the request is withdrawn."""
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _thread_not_found()
    service, runner = _actions(state)
    confirmation = await service.decline(request_id, thread_id=thread_id)
    return await _answered(state, service, runner, thread_id, confirmation)


@router.get(
    "/{thread_id}/events",
    response_class=StreamingResponse,
    responses={**_ERRORS, 200: {"content": _EVENT_STREAM, "description": "Server-Sent Events"}},
)
async def thread_events(
    thread_id: uuid.UUID,
    principal: CurrentPrincipal,
    db: DbSession,
    state: State,
    last_event_id: LastEventId = None,
) -> StreamingResponse:
    """Announcements of what happens in the thread outside the customer's own requests:
    background turns starting and ending, messages added by decisions. Stays open until
    the client disconnects. Visible to the thread's customer and to operators."""
    if await threads.get_thread(db, principal, thread_id) is None:
        raise _thread_not_found()
    runner = state.runner
    timings = DEFAULT_TIMINGS
    on_idle = None
    if runner is not None:
        timings = ReaderTimings(
            ping_seconds=min(DEFAULT_TIMINGS.ping_seconds, runner.lease_seconds / 2)
        )

        async def on_idle() -> None:
            # Without a worker (milestone D), an open conversation is what moves its
            # thread on: a request authorized while the thread was busy starts, and a
            # turn whose process died is taken over.
            async with state.session_factory() as session:
                running = await threads.running_turn_id(session, thread_id)
            if running is not None:
                await runner.take_over_if_expired(running)
            else:
                await runner.kick(thread_id)

    return StreamingResponse(
        count_open_stream(
            "thread",
            follow_thread(
                state.turn_events, thread_id, valid_last_event_id(last_event_id), timings, on_idle
            ),
        ),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
