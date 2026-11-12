"""The action graph against the real backoffice: interrupts, decisions and keys."""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import replace
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver

from agent_core import actions, resilience
from agent_core.actions import ActionRunner, ActionUnavailableError
from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext

pytestmark = pytest.mark.integration

Sandbox = Callable[[str], Awaitable[uuid.UUID]]
ContextFactory = Callable[..., AgentContext]


async def _credit(backoffice: BackofficeClient, account: uuid.UUID, cents: int) -> dict[str, Any]:
    invoice = (await backoffice.invoices(account))[0]
    return {
        "invoice_id": str(invoice.id),
        "amount_cents": cents,
        "reason_code": "service_issue",
        "amount_basis": "customer_request",
    }


async def _cents(backoffice: BackofficeClient, account: uuid.UUID) -> list[int]:
    return [credit.amount_cents for credit in await backoffice.credits(account)]


async def test_a_request_waits_for_the_customer_then_executes_once(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    account = await sandbox("billing_question")
    ctx = context_for(account)
    runner = ActionRunner(InMemorySaver())
    request_id = uuid.uuid4()
    arguments = await _credit(backoffice_client, account, 500)

    waiting = await runner.advance(ctx, request_id, "issue_credit", arguments, "proposed")
    assert waiting.stage == "waiting_for_customer"
    assert await _cents(backoffice_client, account) == []

    done = await runner.advance(ctx, request_id, "issue_credit", arguments, "confirmed")
    assert done.stage == "executed"
    assert done.result is not None
    assert (done.result["data"]["amount"], done.result["replayed"]) == ("$5.00", False)
    # Advancing a finished request again only reports it: nothing runs twice.
    again = await runner.advance(ctx, request_id, "issue_credit", arguments, "confirmed")
    assert again == done
    assert await _cents(backoffice_client, account) == [500]


async def test_a_request_needing_approval_runs_only_once_approved(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    account = await sandbox("billing_question")
    ctx = context_for(account)
    runner = ActionRunner(InMemorySaver())
    request_id = uuid.uuid4()
    arguments = await _credit(backoffice_client, account, 2500)

    pending = await runner.advance(ctx, request_id, "issue_credit", arguments, "pending_approval")
    assert pending.stage == "waiting_for_operator"
    # Still waiting: the same status again resumes nothing.
    again = await runner.advance(ctx, request_id, "issue_credit", arguments, "pending_approval")
    assert again.stage == "waiting_for_operator"
    assert await _cents(backoffice_client, account) == []

    approved = await runner.advance(ctx, request_id, "issue_credit", arguments, "approved")
    assert approved.stage == "executed"
    assert await _cents(backoffice_client, account) == [2500]


@pytest.mark.parametrize(
    ("first", "ending"),
    [("proposed", "cancelled"), ("proposed", "expired"), ("pending_approval", "rejected")],
)
async def test_declined_expired_and_rejected_requests_never_run(
    sandbox: Sandbox,
    context_for: ContextFactory,
    backoffice_client: BackofficeClient,
    first: str,
    ending: str,
) -> None:
    account = await sandbox("billing_question")
    ctx = context_for(account)
    runner = ActionRunner(InMemorySaver())
    request_id = uuid.uuid4()
    arguments = await _credit(backoffice_client, account, 2500)
    await runner.advance(ctx, request_id, "issue_credit", arguments, first)
    ended = await runner.advance(ctx, request_id, "issue_credit", arguments, ending)
    assert ended.stage == "ended"
    # Nothing can bring it back: a later "approval" finds a finished graph.
    late = await runner.advance(ctx, request_id, "issue_credit", arguments, "approved")
    assert late.stage == "ended"
    assert await _cents(backoffice_client, account) == []


async def test_two_requests_with_identical_arguments_are_two_actions(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    """The key is the request's, not the arguments': a customer who asks for the same
    $5 twice, in two requests, gets two credits."""
    account = await sandbox("billing_question")
    ctx = context_for(account)
    runner = ActionRunner(InMemorySaver())
    arguments = await _credit(backoffice_client, account, 500)
    first, second = uuid.uuid4(), uuid.uuid4()
    for request_id in (first, second):
        progress = await runner.advance(ctx, request_id, "issue_credit", arguments, "confirmed")
        assert progress.stage == "executed"
    assert actions.action_key(first) != actions.action_key(second)
    assert await _cents(backoffice_client, account) == [500, 500]


async def test_a_refused_action_is_reported_as_failed(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    ctx = context_for(await sandbox("near_credit_limit"))  # $90 of $100 in 30 days
    arguments = await _credit(backoffice_client, ctx.account_id, 2000)
    progress = await ActionRunner(InMemorySaver()).advance(
        ctx, uuid.uuid4(), "issue_credit", arguments, "approved"
    )
    assert progress.stage == "failed"
    assert progress.result is not None
    assert progress.result["data"]["code"] == "credit_exceeds_rolling_limit"


class _LostResponse(httpx.AsyncBaseTransport):
    """Commits the first credit and then reports 503: the outcome looks unknown."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.keys: list[str] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        response = await self.inner.handle_async_request(request)
        if request.method == "POST" and request.url.path.endswith("/credits"):
            self.keys.append(request.headers["Idempotency-Key"])
            if len(self.keys) == 1:
                await response.aread()
                return httpx.Response(503, json={"error": {"code": "x", "message": "lost"}})
        return response


async def test_an_unanswered_write_is_retried_with_the_same_key(
    sandbox: Sandbox,
    context_for: ContextFactory,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_client: BackofficeClient,
    backoffice_settings: Any,
) -> None:
    account = await sandbox("billing_question")
    lossy = _LostResponse(backoffice_transport)
    async with httpx.AsyncClient(transport=lossy, base_url="http://backoffice.test") as http:
        # Without the client's own retries, which would recover the lost response
        # inside the first call: this test is about the action graph's next attempt.
        ctx = context_for(
            account,
            backoffice=BackofficeClient(
                http,
                backoffice_settings.agent_token,
                retry=resilience.NO_RETRIES,
            ),
        )
        runner = ActionRunner(InMemorySaver())
        request_id = uuid.uuid4()
        arguments = await _credit(backoffice_client, account, 500)
        with pytest.raises(ActionUnavailableError):
            await runner.advance(ctx, request_id, "issue_credit", arguments, "confirmed")
        progress = await runner.advance(ctx, request_id, "issue_credit", arguments, "confirmed")
    assert progress.stage == "executed"
    assert progress.result is not None
    assert progress.result["replayed"] is True
    assert lossy.keys == [actions.action_key(request_id)] * 2
    assert await _cents(backoffice_client, account) == [500]


async def test_the_write_check_runs_before_the_action_and_can_stop_it(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    class LostTurnError(Exception):
        pass

    async def lost() -> None:
        raise LostTurnError

    account = await sandbox("billing_question")
    ctx = replace(context_for(account), before_write=lost)
    arguments = await _credit(backoffice_client, account, 500)
    with pytest.raises(LostTurnError):
        await ActionRunner(InMemorySaver()).advance(
            ctx, uuid.uuid4(), "issue_credit", arguments, "confirmed"
        )
    assert await _cents(backoffice_client, account) == []
