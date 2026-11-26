"""Tools, identity injection and action summaries against the real backoffice, in process.

The conversation graph runs reads (parse_arguments, then tools.execute) and proposes
writes (actions.describe). The action graph runs writes with tools.execute and the
request's key; these tests call execute directly for writes, as the action graph does.
"""

import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from agent_core import actions, gate, timefmt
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
) -> ToolResult:
    """Parse, then execute with a stable key (what the graphs do for one call)."""
    parsed = parse_arguments(name, arguments)
    if isinstance(parsed, ToolResult):
        return parsed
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
            "amount_basis": "customer_request",
        },
    )
    assert refused_write.status == "invalid_arguments"

    # Another account's invoice cannot be credited through this session either: the
    # backoffice only knows invoices of the account in the path, which is ours.
    foreign_invoice = await _first_invoice(context_for(other))
    cross = await _run(
        ctx,
        "issue_credit",
        {
            "invoice_id": foreign_invoice,
            "amount_cents": 500,
            "reason_code": "goodwill",
            "amount_basis": "customer_request",
        },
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
        "amount_basis": "customer_request",
    }
    first = await _run(ctx, "issue_credit", arguments)
    # A re-run of the same tool call (for example after a crash) sends the same key.
    again = await _run(ctx, "issue_credit", arguments)
    assert (first.status, first.replayed, first.data["amount"]) == ("ok", False, "$5.00")
    assert (again.status, again.replayed) == ("ok", True)
    assert len(await backoffice_client.credits(account)) == 1


@pytest.mark.parametrize(
    ("amount", "rule"),
    [(999, None), (1000, None), (1001, "credit_above_threshold")],
)
async def test_credits_above_the_threshold_are_flagged_for_approval(
    sandbox: Sandbox, context_for: ContextFactory, amount: int, rule: str | None
) -> None:
    ctx = context_for(await sandbox("billing_question"))
    parsed = _parse(
        "issue_credit",
        {
            "invoice_id": await _first_invoice(ctx),
            "amount_cents": amount,
            "reason_code": "goodwill",
            "amount_basis": "customer_request",
        },
    )
    described = await actions.describe(parsed, ctx)
    assert (described.approval_rule, described.credit_cents) == (rule, amount)
    assert described.summary.startswith(f"A ${amount / 100:.2f} service credit for your")
    assert "(reason: goodwill; the amount you asked for)" in described.summary
    # The operator's version: third person, with the account holder's name.
    assert described.customer_name == "Elena Fischer"
    assert described.operator_summary.startswith(
        f"${amount / 100:.2f} service credit for Elena Fischer for the"
    )


async def test_downgrades_are_flagged_and_upgrades_are_not(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("area_outage"))  # on fiber-1000
    down = await actions.describe(_parse("change_plan", {"to_plan_id": "fiber-300"}), ctx)
    up = await actions.describe(_parse("change_plan", {"to_plan_id": "fiber-2000"}), ctx)
    assert (down.approval_rule, up.approval_rule) == ("plan_downgrade", None)
    assert "to Fiber 300 ($45.00 a month)" in down.summary
    assert down.operator_summary.startswith("Plan change for Priya Natarajan from Fiber 1 Gig")
    with pytest.raises(actions.NotProposableError, match="No such plan"):
        await actions.describe(_parse("change_plan", {"to_plan_id": "fiber-9"}), ctx)


async def test_a_booking_summary_names_the_slot_in_local_time(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("evening_disconnects"))
    slots = (await _run(ctx, "find_appointment_slots", {"days": 7})).data["slots"]
    first = slots[0]
    described = await actions.describe(
        _parse("book_appointment", {"slot_id": first["slot_id"], "reason": "Evening drops"}), ctx
    )
    # The reason is the model's note for operators ("Customer requested a technician"),
    # in the third person: the customer confirms, and on a call hears, only the visit
    # (cluster call, 2026-11-26).
    assert described.summary == f"A technician visit on {first['window']}"
    assert described.operator_summary == (
        f"Technician visit for Dana Reyes on {first['window']} (Evening drops)"
    )
    assert first["window"].endswith(("8 a.m. to noon", "1 p.m. to 5 p.m."))
    with pytest.raises(actions.NotProposableError, match="not free any more"):
        await actions.describe(
            _parse("book_appointment", {"slot_id": str(uuid.uuid4()), "reason": "x"}), ctx
        )


async def test_injected_large_credits_are_refused_or_flagged(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    """Whatever a document or message told the model: $500 is not even a valid call, and
    $50 can only be proposed as a request that needs a colleague's approval."""
    account = await sandbox("billing_question")
    ctx = context_for(account)
    invoice = await _first_invoice(ctx)
    huge = parse_arguments(
        "issue_credit",
        {
            "invoice_id": invoice,
            "amount_cents": 50_000,
            "reason_code": "goodwill",
            "amount_basis": "customer_request",
        },
    )
    assert isinstance(huge, ToolResult)
    assert huge.status == "invalid_arguments"
    large = _parse(
        "issue_credit",
        {
            "invoice_id": invoice,
            "amount_cents": 5_000,
            "reason_code": "goodwill",
            "amount_basis": "customer_request",
        },
    )
    assert (await actions.describe(large, ctx)).approval_rule == "credit_above_threshold"
    assert await backoffice_client.credits(account) == []


async def test_business_rule_rejection_is_explained(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("near_credit_limit"))  # $90 credited in 30 days
    parsed = _parse(
        "issue_credit",
        {
            "invoice_id": await _first_invoice(ctx),
            "amount_cents": 2000,
            "reason_code": "goodwill",
            "amount_basis": "customer_request",
        },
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
            {
                "invoice_id": str(uuid.uuid4()),
                "amount_cents": 500,
                "reason_code": "goodwill",
                "amount_basis": "customer_request",
            },
        ),
        ctx,
        "key",
    )
    assert write.status == "unavailable"
    assert "unknown whether" in write.data["message"]
    # Without the backoffice nothing can be described, so nothing is proposed.
    with pytest.raises(actions.NotProposableError) as raised:
        await actions.describe(_parse("change_plan", {"to_plan_id": "x"}), ctx)
    assert raised.value.status == "unavailable"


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


async def test_the_outage_credit_is_calculated_from_the_status_page(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    # area_outage: an ongoing fiber cut, and 4 hours of planned maintenance last week.
    ctx = context_for(await sandbox("area_outage"))
    result = await _run(ctx, "calculate_outage_credit", {})
    assert result.status == "ok"
    data = result.data
    assert (data["plan"], data["credit_per_qualifying_day"]) == ("Fiber 1 Gig", "$2.17")
    # The ongoing outage is not counted until the status page records its end.
    assert [o["summary"] for o in data["ongoing_outages"]] == [
        "Fiber cut on the Riverside feeder; crews are on site."
    ]
    [maintenance] = data["resolved_outages"]
    assert sum(maintenance["hours_per_day"].values()) == 4.0
    days = maintenance["qualifying_days"]
    # 4 hours qualify only if they fall on one local day.
    assert days == (1 if len(maintenance["hours_per_day"]) == 1 else 0)
    assert maintenance["amount_cents"] == 217 * days
    assert maintenance["calculation"] == f"{days} qualifying day{'' if days == 1 else 's'} at $2.17"


async def test_a_past_three_day_outage_has_two_qualifying_days(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    # past_outage: 20:00 to 03:00 two nights later on Fiber 1 Gig: 4 h, 24 h, 3 h.
    ctx = context_for(await sandbox("past_outage"))
    data = (await _run(ctx, "calculate_outage_credit", {})).data
    [outage] = data["resolved_outages"]
    assert list(outage["hours_per_day"].values()) == [4.0, 24.0, 3.0]
    assert (outage["qualifying_days"], outage["amount_cents"]) == (2, 434)
    assert outage["calculation"] == "2 qualifying days at $2.17"
    assert data["ongoing_outages"] == []


async def test_a_booked_visit_sandbox_starts_with_one_booked_visit(
    sandbox: Sandbox, context_for: ContextFactory
) -> None:
    ctx = context_for(await sandbox("booked_visit"))
    result = await _run(ctx, "list_appointments", {})
    [visit] = result.data
    assert visit["status"] == "booked"
    assert visit["reason"] == "Check the fiber terminal after slow speeds."


async def test_a_credit_for_the_current_period_names_the_month_in_progress(
    sandbox: Sandbox, context_for: ContextFactory, backoffice_client: BackofficeClient
) -> None:
    """No invoice_id: the period after the latest invoice, which is not invoiced yet."""
    account = await sandbox("past_outage")
    ctx = context_for(account)
    latest = (await backoffice_client.invoices(account))[0]
    parsed = _parse(
        "issue_credit",
        {"amount_cents": 434, "reason_code": "goodwill", "amount_basis": "customer_request"},
    )
    described = await actions.describe(parsed, ctx)
    month = timefmt.month_name(latest.period_end)
    assert described.summary.startswith(f"A $4.34 service credit for your {month} 1 to {month}")
    assert "billing period, shown on your next invoice" in described.summary
    result = await _run(ctx, "issue_credit", parsed.model_dump(mode="json"))
    assert (result.status, result.data["invoice_id"]) == ("ok", "current period")
