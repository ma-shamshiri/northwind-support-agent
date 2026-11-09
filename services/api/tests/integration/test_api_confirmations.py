"""Confirmations and the split-credit rule, against the API's database and a real
backoffice, through the API's ActionService (the conversation path is covered by
test_api_turns and test_api_demo_mode)."""

import asyncio
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx
import pytest
from langgraph.checkpoint.memory import InMemorySaver
from pydantic import SecretStr
from sqlalchemy import Engine, create_engine, text

from agent_core.actions import ActionRunner
from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext, KnowledgeResult
from agent_core.policy import review_credit
from northwind_api.action_service import POLICY_UNAVAILABLE, ActionService
from northwind_api.config import Settings
from northwind_api.db import create_engine as create_async_engine
from northwind_api.db import create_session_factory
from northwind_api.models import ActionRequest, ActionStatus
from northwind_backoffice.config import Settings as BackofficeSettings

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]

S = ActionStatus
APPROVAL_TTL = 86_400


class _NoKnowledge:
    async def search(self, query: str) -> KnowledgeResult:
        raise AssertionError("not used")


class _NoHandoffs:
    async def record(self, thread_id: uuid.UUID, call_id: str, reason: str, summary: str) -> str:
        raise AssertionError("not used")


class _Backoffice(httpx.AsyncBaseTransport):
    """The in-process backoffice, optionally slow or down for the credit history."""

    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner
        self.history_delay = 0.0
        self.history_down = False

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/credits"):
            if self.history_down:
                raise httpx.ConnectError("down", request=request)
            await asyncio.sleep(self.history_delay)
        return await self.inner.handle_async_request(request)


@dataclass
class World:
    service: ActionService
    transport: _Backoffice
    backoffice: BackofficeClient
    client: httpx.AsyncClient
    db_engine: Engine
    backoffice_engine: Engine

    async def customer(self, scenario: str = "billing_question") -> tuple[uuid.UUID, uuid.UUID]:
        session = await self.client.post("/v1/sessions/demo", json={"scenario": scenario})
        user_id = uuid.UUID(session.json()["user"]["id"])
        with self.db_engine.connect() as conn:
            account = conn.scalar(
                text("SELECT backoffice_account_id FROM users WHERE id = :id"), {"id": user_id}
            )
        return user_id, account

    def thread(self, user_id: uuid.UUID) -> uuid.UUID:
        thread_id = uuid.uuid4()
        with self.db_engine.begin() as conn:
            conn.execute(
                text("INSERT INTO threads (id, owner_id) VALUES (:id, :owner)"),
                {"id": thread_id, "owner": user_id},
            )
        return thread_id

    def turn(self, thread_id: uuid.UUID, *, running: bool = False) -> uuid.UUID:
        """A customer turn of the thread, finished unless `running`."""
        message_id, turn_id = uuid.uuid4(), uuid.uuid4()
        with self.db_engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO messages (id, thread_id, role, content, client_message_id)"
                    " VALUES (:id, :thread, 'user', 'Hi', :client)"
                ),
                {"id": message_id, "thread": thread_id, "client": uuid.uuid4()},
            )
            conn.execute(
                text(
                    "INSERT INTO agent_turns (id, thread_id, user_message_id, status, finished_at)"
                    " VALUES (:id, :thread, :message, :status, :finished)"
                    if not running
                    else "INSERT INTO agent_turns (id, thread_id, user_message_id, status)"
                    " VALUES (:id, :thread, :message, :status)"
                ),
                {
                    "id": turn_id,
                    "thread": thread_id,
                    "message": message_id,
                    "status": "running" if running else "completed",
                    "finished": None if running else "now",
                },
            )
        return turn_id

    def ctx(self, account_id: uuid.UUID, thread_id: uuid.UUID) -> AgentContext:
        return AgentContext(
            thread_id=thread_id,
            account_id=account_id,
            backoffice=self.backoffice,
            knowledge=_NoKnowledge(),
            handoffs=_NoHandoffs(),
        )

    async def credit_request(
        self, thread_id: uuid.UUID, account_id: uuid.UUID, cents: int
    ) -> tuple[ActionRequest, uuid.UUID]:
        """A credit proposed in one finished turn; returns it and a later turn."""
        proposing = self.turn(thread_id)
        invoice = (await self.backoffice.invoices(account_id))[0]
        request = await self.service.propose(
            thread_id=thread_id,
            account_id=account_id,
            turn_id=proposing,
            call_id=f"call_{uuid.uuid4().hex[:8]}",
            action="issue_credit",
            arguments={
                "invoice_id": str(invoice.id),
                "amount_cents": cents,
                "reason_code": "service_issue",
                "amount_basis": "customer_request",
                "note": "",
            },
            summary=f"A ${cents / 100:.2f} service credit",
            credit_cents=cents,
            approval_rule=review_credit(cents, 0).rule,
            ctx=self.ctx(account_id, thread_id),
        )
        return request, self.turn(thread_id)

    async def confirm(
        self, request: ActionRequest, turn_id: uuid.UUID | None
    ) -> tuple[ActionRequest | None, str | None]:
        confirmation = await self.service.confirm(
            request.id,
            thread_id=request.thread_id,
            confirming_turn_id=turn_id,
            ctx=self.ctx(request.account_id, request.thread_id),
        )
        return confirmation.request, confirmation.refused

    def audit(self, request_id: uuid.UUID) -> list[str]:
        with self.db_engine.connect() as conn:
            return list(
                conn.scalars(
                    text(
                        "SELECT event FROM audit_events WHERE action_request_id = :id ORDER BY id"
                    ),
                    {"id": request_id},
                )
            )

    def backdate_credits(self, account_id: uuid.UUID, days: int) -> None:
        with self.backoffice_engine.begin() as conn:
            conn.execute(
                text(
                    "UPDATE credits SET created_at = now() - make_interval(days => :days)"
                    " WHERE account_id = :account"
                ),
                {"days": days, "account": account_id},
            )


@pytest.fixture
async def world(
    settings: Settings,
    client: httpx.AsyncClient,
    db_engine: Engine,
    backoffice_transport: httpx.AsyncBaseTransport,
    backoffice_settings: BackofficeSettings,
) -> AsyncIterator[World]:
    engine = create_async_engine(settings.database_url)
    transport = _Backoffice(backoffice_transport)
    http = httpx.AsyncClient(transport=transport, base_url="http://backoffice.test")
    backoffice_engine = create_engine(backoffice_settings.database_url.get_secret_value())
    service = ActionService(
        sessions=create_session_factory(engine),
        runner=ActionRunner(InMemorySaver()),
        confirmation_ttl_seconds=1800,
        approval_ttl_seconds=APPROVAL_TTL,
    )
    yield World(
        service,
        transport,
        BackofficeClient(http, SecretStr(backoffice_settings.agent_token.get_secret_value())),
        client,
        db_engine,
        backoffice_engine,
    )
    await http.aclose()
    await engine.dispose()
    backoffice_engine.dispose()


async def _executed(world: World, request: ActionRequest) -> ActionRequest:
    return await world.service.advance(request.id, world.ctx(request.account_id, request.thread_id))


# --- Who may confirm, and when ------------------------------------------------------


async def test_the_turn_that_proposed_a_request_can_never_confirm_it(world: World) -> None:
    user, account = await world.customer()
    thread = world.thread(user)
    request, _ = await world.credit_request(thread, account, 500)
    confirmed, refused = await world.confirm(request, request.proposed_turn_id)
    assert refused == "same_turn"
    assert confirmed is not None
    assert confirmed.status == S.PROPOSED
    assert world.audit(request.id) == ["proposed"]


async def test_the_button_waits_until_the_proposing_turn_has_finished(world: World) -> None:
    user, account = await world.customer()
    thread = world.thread(user)
    running = world.turn(thread, running=True)
    request = await world.service.propose(
        thread_id=thread,
        account_id=account,
        turn_id=running,
        call_id="call_1",
        action="cancel_appointment",
        arguments={"appointment_id": str(uuid.uuid4())},
        summary="Cancel your technician visit",
        credit_cents=None,
        approval_rule=None,
        ctx=world.ctx(account, thread),
    )
    _, refused = await world.confirm(request, None)
    assert refused == "proposal_not_finished"


async def test_a_proposal_repeated_by_a_resumed_run_is_one_request(world: World) -> None:
    user, account = await world.customer()
    thread = world.thread(user)
    turn = world.turn(thread)
    arguments = {"appointment_id": str(uuid.uuid4())}
    common: dict[str, Any] = {
        "thread_id": thread,
        "account_id": account,
        "turn_id": turn,
        "call_id": "call_same",
        "action": "cancel_appointment",
        "arguments": arguments,
        "summary": "Cancel your technician visit",
        "credit_cents": None,
        "approval_rule": None,
        "ctx": world.ctx(account, thread),
    }
    first = await world.service.propose(**common)
    again = await world.service.propose(**common)
    assert first.id == again.id


async def test_a_request_of_another_conversation_cannot_be_confirmed(world: World) -> None:
    user, account = await world.customer()
    request, later = await world.credit_request(world.thread(user), account, 500)
    other = world.thread(user)
    confirmation = await world.service.confirm(
        request.id,
        thread_id=other,
        confirming_turn_id=later,
        ctx=world.ctx(account, other),
    )
    assert (confirmation.request, confirmation.refused) == (None, "not_found")


async def test_a_declined_request_cannot_be_confirmed_afterwards(world: World) -> None:
    user, account = await world.customer()
    request, later = await world.credit_request(world.thread(user), account, 500)
    declined = await world.service.decline(request.id, thread_id=request.thread_id)
    assert declined.request is not None
    assert declined.request.status == S.CANCELLED
    _, refused = await world.confirm(request, later)
    assert refused == "not_waiting"
    assert world.audit(request.id) == ["proposed", "declined"]


# --- What happens after a confirmation ----------------------------------------------


async def test_a_small_credit_runs_after_the_confirmation(world: World) -> None:
    user, account = await world.customer()
    request, later = await world.credit_request(world.thread(user), account, 500)
    confirmed, refused = await world.confirm(request, later)
    assert refused is None
    assert confirmed is not None
    assert (confirmed.status, confirmed.confirmed_turn_id) == (S.CONFIRMED, later)
    executed = await _executed(world, confirmed)
    assert executed.status == S.EXECUTED
    assert executed.result is not None
    assert executed.result["data"]["amount"] == "$5.00"
    assert world.audit(request.id) == ["proposed", "confirmed", "executed"]
    assert [c.amount_cents for c in await world.backoffice.credits(account)] == [500]


async def test_a_large_credit_waits_for_an_operator_with_its_reason(world: World) -> None:
    user, account = await world.customer()
    request, later = await world.credit_request(world.thread(user), account, 2500)
    confirmed, _ = await world.confirm(request, later)
    assert confirmed is not None
    assert confirmed.status == S.PENDING_APPROVAL
    assert confirmed.policy is not None
    assert (confirmed.policy["needs_approval"], confirmed.policy["rule"]) == (
        True,
        "credit_above_threshold",
    )
    # The other credits are added up anyway, for the operator's review.
    assert (confirmed.policy["issued_cents"], confirmed.policy["waiting_cents"]) == (0, 0)
    with world.db_engine.connect() as conn:
        seconds = conn.scalar(
            text(
                "SELECT extract(epoch FROM expires_at - now()) FROM action_requests WHERE id = :id"
            ),
            {"id": request.id},
        )
    assert APPROVAL_TTL - 60 < seconds <= APPROVAL_TTL
    assert world.audit(request.id) == ["proposed", "confirmed", "approval_requested"]
    # The graph waits for the operator; nothing was sent.
    assert (await _executed(world, confirmed)).status == S.PENDING_APPROVAL
    assert await world.backoffice.credits(account) == []


# --- The split-credit rule, across conversations ------------------------------------


async def test_a_credit_issued_in_another_conversation_counts(world: World) -> None:
    user, account = await world.customer()
    first, later = await world.credit_request(world.thread(user), account, 800)
    done, _ = await world.confirm(first, later)
    assert done is not None
    assert (await _executed(world, done)).status == S.EXECUTED

    second, later = await world.credit_request(world.thread(user), account, 800)
    confirmed, _ = await world.confirm(second, later)
    assert confirmed is not None
    assert confirmed.status == S.PENDING_APPROVAL
    assert confirmed.policy is not None
    assert confirmed.policy["rule"] == "combined_credits_above_threshold"
    assert (confirmed.policy["issued_cents"], confirmed.policy["waiting_cents"]) == (800, 0)


async def test_a_request_waiting_in_another_conversation_counts(world: World) -> None:
    user, account = await world.customer()
    big, later = await world.credit_request(world.thread(user), account, 2500)
    waiting, _ = await world.confirm(big, later)
    assert waiting is not None
    assert waiting.status == S.PENDING_APPROVAL

    small, later = await world.credit_request(world.thread(user), account, 500)
    confirmed, _ = await world.confirm(small, later)
    assert confirmed is not None
    assert confirmed.status == S.PENDING_APPROVAL
    assert confirmed.policy is not None
    assert (confirmed.policy["issued_cents"], confirmed.policy["waiting_cents"]) == (0, 2500)


async def test_credits_older_than_the_window_do_not_count(world: World) -> None:
    user, account = await world.customer()
    first, later = await world.credit_request(world.thread(user), account, 800)
    done, _ = await world.confirm(first, later)
    assert done is not None
    await _executed(world, done)
    world.backdate_credits(account, days=8)

    second, later = await world.credit_request(world.thread(user), account, 800)
    confirmed, _ = await world.confirm(second, later)
    assert confirmed is not None
    assert confirmed.status == S.CONFIRMED
    assert confirmed.policy is not None
    assert confirmed.policy["issued_cents"] == 0


async def test_only_the_last_7_days_of_the_credit_history_count(world: World) -> None:
    # near_credit_limit: $50 credited 5 days ago and $40 twelve days ago.
    user, account = await world.customer("near_credit_limit")
    request, later = await world.credit_request(world.thread(user), account, 500)
    confirmed, _ = await world.confirm(request, later)
    assert confirmed is not None
    assert confirmed.status == S.PENDING_APPROVAL
    assert confirmed.policy is not None
    assert confirmed.policy["issued_cents"] == 5000


async def test_two_conversations_confirming_at_once_cannot_both_stay_under(world: World) -> None:
    """$6 and $6 in two conversations at the same moment: the account lock makes the
    second confirmation see the first, so one of them goes to an operator."""
    user, account = await world.customer()
    a, later_a = await world.credit_request(world.thread(user), account, 600)
    b, later_b = await world.credit_request(world.thread(user), account, 600)
    # Slow history reads widen the window in which both could miss each other.
    world.transport.history_delay = 0.3
    results = await asyncio.gather(world.confirm(a, later_a), world.confirm(b, later_b))
    statuses = sorted(request.status for request, _ in results if request is not None)
    assert statuses == sorted([S.CONFIRMED, S.PENDING_APPROVAL])


async def test_without_the_credit_history_a_credit_goes_to_an_operator(world: World) -> None:
    user, account = await world.customer()
    request, later = await world.credit_request(world.thread(user), account, 500)
    world.transport.history_down = True
    confirmed, _ = await world.confirm(request, later)
    assert confirmed is not None
    assert confirmed.status == S.PENDING_APPROVAL
    assert confirmed.policy == {"needs_approval": True, "rule": POLICY_UNAVAILABLE}
