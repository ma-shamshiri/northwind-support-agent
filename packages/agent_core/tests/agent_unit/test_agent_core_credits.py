"""Outage credit calculation, checked against the knowledge base's own examples."""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from langchain_core.messages import BaseMessage, ToolMessage

from agent_core.credits import outage_credit_cents, outage_days, per_day_cents
from agent_core.graph import _amount_problem, outage_calculations
from agent_core.tools import IssueCredit

CHICAGO = ZoneInfo("America/Chicago")
INVOICE = "6a1d0c7e-3f7e-4c56-9a7e-5c1b2f0e9d11"


def _at(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=CHICAGO)


def test_one_day_of_service_is_the_monthly_price_over_30_rounded_half_up() -> None:
    # outage-credits.md: Fiber 300 $1.50, Fiber 1 Gig $2.17, Fiber 2 Gig $3.00.
    assert [per_day_cents(c) for c in (4500, 6500, 9000)] == [150, 217, 300]


def test_an_outage_across_midnight_under_4_hours_each_day_does_not_qualify() -> None:
    # "starts at 22:00 and ends at 03:00 the next morning is 2 hours on one day and 3
    # hours on the next, so neither day qualifies"
    days = outage_days(_at("2026-10-08T22:00"), _at("2026-10-09T03:00"), CHICAGO)
    assert [(d.hours, d.qualifies) for d in days] == [(2.0, False), (3.0, False)]
    assert outage_credit_cents(days, 6500) == 0


def test_the_knowledge_base_three_day_example() -> None:
    # "from 18:00 on 8 October to 14:00 on 10 October qualifies on all three days:
    # 6 hours, 24 hours and 14 hours"; three days of Fiber 1 Gig is $6.51.
    days = outage_days(_at("2026-10-08T18:00"), _at("2026-10-10T14:00"), CHICAGO)
    assert [d.hours for d in days] == [6.0, 24.0, 14.0]
    assert outage_credit_cents(days, 6500) == 651


def test_days_are_local_calendar_days_including_daylight_saving() -> None:
    # 1 November 2026 has 25 hours in Chicago (clocks go back at 2 a.m.).
    days = outage_days(_at("2026-11-01T00:00"), _at("2026-11-02T00:00"), CHICAGO)
    assert [d.hours for d in days] == [25.0]
    # An outage given in UTC is counted on the customer's local days.
    utc = ZoneInfo("UTC")
    start = datetime(2026, 10, 9, 3, 0, tzinfo=utc)  # 22:00 on 8 October in Chicago
    end = datetime(2026, 10, 9, 9, 0, tzinfo=utc)  # 04:00 on 9 October
    assert [(d.day.day, d.hours) for d in outage_days(start, end, CHICAGO)] == [(8, 2.0), (9, 4.0)]


def _credit(cents: int, reason: str, basis: str) -> IssueCredit:
    return IssueCredit.model_validate(
        {"invoice_id": INVOICE, "amount_cents": cents, "reason_code": reason, "amount_basis": basis}
    )


def _calculation(cents: int, status: str = "ok") -> ToolMessage:
    outage = {"amount_cents": cents, "calculation": "2 qualifying days at $2.17"}
    body = json.dumps({"resolved_outages": [outage]})
    content = (
        f'<tool_result name="calculate_outage_credit" status="{status}">\n{body}\n</tool_result>'
    )
    return ToolMessage(content=content, tool_call_id="c", name="calculate_outage_credit")


def test_only_amounts_the_calculation_returned_are_found() -> None:
    messages: list[BaseMessage] = [_calculation(434), _calculation(999, status="unavailable")]
    assert outage_calculations(messages) == {434: "2 qualifying days at $2.17"}


def test_an_outage_credit_must_use_a_calculated_amount() -> None:
    calculated = {434: "2 qualifying days at $2.17"}
    assert _amount_problem(_credit(434, "outage", "outage_calculation"), calculated) is None
    # The model's own figure, or one from a document or the customer, is refused.
    problem = _amount_problem(_credit(500, "outage", "outage_calculation"), calculated)
    assert problem is not None
    assert "calculate_outage_credit" in problem
    assert _amount_problem(_credit(434, "outage", "outage_calculation"), {}) is not None


def test_each_reason_needs_its_basis() -> None:
    assert _amount_problem(_credit(434, "outage", "customer_request"), {}) is not None
    assert _amount_problem(_credit(4900, "billing_error", "customer_request"), {}) is not None
    assert _amount_problem(_credit(4900, "billing_error", "overcharge"), {}) is None
    assert _amount_problem(_credit(500, "service_issue", "overcharge"), {}) is not None
    assert _amount_problem(_credit(500, "service_issue", "customer_request"), {}) is None
    assert _amount_problem(_credit(500, "goodwill", "customer_request"), {}) is None
