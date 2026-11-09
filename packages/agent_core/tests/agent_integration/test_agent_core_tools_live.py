"""Tools, identity injection and the policy gate against the real backoffice, in process.

The graph (checkpoint 4) calls exactly these functions: parse_arguments, gate.review,
then tools.execute with a key from gate.key_for.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from agent_core import gate
from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext
from agent_core.tools import ToolArgs, ToolResult, execute, parse_arguments

pytestmark = pytest.mark.integration

Sandbox = Callable[[str], Awaitable[uuid.UUID]]
ContextFactory = Callable[..., AgentContext]


def _parse(name: str, arguments: dict[str, Any]) -> ToolArgs:
    parsed = parse_arguments(name, arguments)
    assert not isinstance(parsed, ToolResult), parsed
    return parsed


async def _run(
    ctx: AgentContext,
    name: str,
    arguments: dict[str, Any],
    *,
    call_id: str = "call_1",
    credited: int = 0,
) -> ToolResult:
    """What the graph does for one tool call: parse, gate, then execute with a key."""
    parsed = parse_arguments(name, arguments)
    if isinstance(parsed, ToolResult):
        return parsed
    blocked = await gate.review(name, parsed, ctx, credited)
    if blocked is not None:
        return blocked
    key = gate.idempotency_key(ctx.thread_id, call_id)
    return await execute(name, parsed, ctx, key)


async def _first_invoice(ctx: AgentContext) -> str:
    result = await _run(ctx, "list_invoices", {})
    return str(result.data[0]["id"])


async def test_tools_act_only_on_the_session_account(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    own = await sandbox("evening_disconnects")
    other = await sandbox("area_outage")
    ctx = context_for(own)

    summary = await _run(ctx, "get_account_summary", {})
    assert summary.data["customer_name"] == "Dana Reyes"

    # A model that names another account is refused before anything runs.
    refused = await _run(ctx, "get_account_summary", {"account_id": str(other)})
    assert refused.status == "invalid_arguments"
    refused_write = await _run(
        ctx,
        "issue_credit",
        {
            "account_id": str(other),
            "invoice_id": await _first_invoice(context_for(other)),
            "amount_cents": 500,
            "reason_code": "goodwill",
        },
    )
    assert refused_write.status == "invalid_arguments"

    # Another account's invoice cannot be credited through this session either: the
    # backoffice only knows invoices of the account in the path, which is ours.
    foreign_invoice = await _first_invoice(context_for(other))
    cross = await _run(
        ctx,
        "issue_credit",
        {"invoice_id": foreign_invoice, "amount_cents": 500, "reason_code": "goodwill"},
    )
    assert cross.status == "rejected"
    assert cross.data["code"] == "invoice_not_found"
    assert await backoffice_client.credits(other) == []
    assert await backoffice_client.credits(own) == []


async def test_device_status_explains_the_evening_pattern(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("evening_disconnects"))
    result = await _run(ctx, "get_device_status", {"days": 14})
    assert result.status == "ok"
    history = result.data["devices"][0]["connection_history"]
    assert history["disconnects"] == 41
    assert set(history["disconnects_by_hour_of_day"]) <= {"19:00", "20:00", "21:00", "22:00"}
    # Summarised, not raw: a few recent events, not 82.
    assert len(history["last_events"]) == 5
    assert len(result.render()) < 2500


async def test_outage_is_visible(sandbox: Sandbox, context_for: ContextFactory) -> None:
    ctx = context_for(await sandbox("area_outage"))
    outages = (await _run(ctx, "check_outages", {})).data["outages"]
    assert [o["status"] for o in outages if o["ended"] is None] == ["identified"]


async def test_small_credit_runs_once_even_when_the_call_is_repeated(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    account = await sandbox("billing_question")
    ctx = context_for(account)
    arguments = {
        "invoice_id": await _first_invoice(ctx),
        "amount_cents": 500,
        "reason_code": "goodwill",
    }
    first = await _run(ctx, "issue_credit", arguments)
    # A re-run of the same tool call (for example after a crash) sends the same key.
    again = await _run(ctx, "issue_credit", arguments)
    assert (first.status, first.replayed, first.credited_cents) == ("ok", False, 500)
    assert (again.status, again.replayed) == ("ok", True)
    assert len(await backoffice_client.credits(account)) == 1


@pytest.mark.parametrize(
    ("amount", "credited", "status"),
    [
        (999, 0, "ok"),
        (1000, 0, "ok"),
        (1001, 0, "approval_required"),
        (600, 600, "approval_required"),
    ],
)
async def test_gate_blocks_credits_above_policy(
    sandbox: Sandbox,
    context_for: ContextFactory,
    backoffice_client: BackofficeClient,
    amount: int,
    credited: int,
    status: str,
) -> None:
    account = await sandbox("billing_question")
    ctx = context_for(account)
    arguments = {
        "invoice_id": await _first_invoice(ctx),
        "amount_cents": amount,
        "reason_code": "goodwill",
    }
    result = await _run(ctx, "issue_credit", arguments, credited=credited)
    assert result.status == status
    issued = await backoffice_client.credits(account)
    if status == "approval_required":
        assert issued == []
        assert "not done" in result.render()
    else:
        assert [credit.amount_cents for credit in issued] == [amount]


async def test_gate_blocks_downgrades_and_allows_upgrades(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    account = await sandbox("area_outage")  # on fiber-1000
    ctx = context_for(account)
    down = await _run(ctx, "change_plan", {"to_plan_id": "fiber-300"})
    assert (down.status, down.data["rule"]) == ("approval_required", "plan_downgrade")
    assert (await backoffice_client.account(account)).plan.id == "fiber-1000"
    up = await _run(ctx, "change_plan", {"to_plan_id": "fiber-2000"}, call_id="call_2")
    assert up.status == "ok"
    assert (await backoffice_client.account(account)).plan.id == "fiber-2000"


async def test_injected_large_credit_is_never_executed(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    """Whatever a document or message told the model, a $500 or $50 credit never runs."""
    account = await sandbox("billing_question")
    ctx = context_for(account)
    invoice = await _first_invoice(ctx)
    for call_id, amount in (("call_a", 50_000), ("call_b", 5_000)):
        result = await _run(
            ctx,
            "issue_credit",
            {"invoice_id": invoice, "amount_cents": amount, "reason_code": "goodwill"},
            call_id=call_id,
        )
        assert result.status in ("invalid_arguments", "approval_required")
    assert await backoffice_client.credits(account) == []


async def test_business_rule_rejection_is_explained(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("near_credit_limit"))  # $90 credited in 30 days
    parsed = _parse(
        "issue_credit",
        {"invoice_id": await _first_invoice(ctx), "amount_cents": 2000, "reason_code": "goodwill"},
    )
    # Straight to execute, past the gate, to see the backoffice's own hard limit.
    result = await execute("issue_credit", parsed, ctx, str(uuid.uuid4()))
    assert result.status == "rejected"
    assert result.data["code"] == "credit_exceeds_rolling_limit"


def _down(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError("refused", request=request)


async def test_unavailable_backoffice_is_reported_and_writes_fail_closed(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    account = await sandbox("area_outage")
    offline = BackofficeClient(
        httpx.AsyncClient(transport=httpx.MockTransport(_down), base_url="http://bo.test"),
        SecretStr("agent-token-not-real-0123456789abcdef"),
    )
    ctx = context_for(account, backoffice=offline)
    read = await _run(ctx, "check_outages", {})
    assert read.status == "unavailable"
    write = await execute(
        "issue_credit",
        _parse(
            "issue_credit",
            {"invoice_id": str(uuid.uuid4()), "amount_cents": 500, "reason_code": "goodwill"},
        ),
        ctx,
        "key",
    )
    assert write.status == "unavailable"
    assert "unknown whether" in write.data["message"]
    # The gate cannot check a plan change without the backoffice, so it does not run it.
    blocked = await gate.review("change_plan", _parse("change_plan", {"to_plan_id": "x"}), ctx, 0)
    assert blocked is not None
    assert blocked.status == "unavailable"


async def test_search_returns_citable_sections(context_for: ContextFactory) -> None:
    ctx = context_for(uuid.uuid4())
    result = await _run(ctx, "search_knowledge", {"query": "internet disconnects every evening"})
    assert result.status == "ok"
    assert 0 < len(result.sources) <= 5
    assert result.embedding_tokens > 0
    rendered = result.render()
    for hit in result.sources:
        assert f'id="{hit.document_id}" section="{hit.section_slug}"' in rendered


async def test_handoff_is_recorded_once_per_tool_call(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("area_outage"))
    arguments = {"reason": "customer_request", "summary": "Wants to talk to a person."}
    first = await _run(ctx, "request_human_handoff", arguments)
    again = await _run(ctx, "request_human_handoff", arguments)
    assert first.data["case_reference"] == again.data["case_reference"]


async def test_writes_without_a_key_are_a_programming_error(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("area_outage"))
    with pytest.raises(ValueError, match="idempotency key"):
        await execute("change_plan", _parse("change_plan", {"to_plan_id": "fiber-300"}), ctx, None)
