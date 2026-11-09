"""The customer's message once an action ran: friendly, and built only from the stored
request and the backoffice's answer."""

from typing import Any

import pytest

from northwind_api.action_service import outcome_text
from northwind_api.models import ActionRequest, ActionStatus

WINDOW = "Tuesday, November 10, 8 a.m. to noon"


def _executed(action: str, summary: str, data: dict[str, Any] | None) -> ActionRequest:
    result = None if data is None else {"status": "ok", "data": data, "replayed": False}
    return ActionRequest(
        action=action, summary=summary, status=ActionStatus.EXECUTED, result=result
    )


@pytest.mark.parametrize(
    ("action", "summary", "data", "expected"),
    [
        (
            "issue_credit",
            "A $5.00 service credit for your October 1 to October 31, 2026 billing period,"
            " shown on your next invoice (reason: service issue; the amount you asked for)",
            {"amount": "$5.00"},
            "All set: a $5.00 service credit for your October 1 to October 31, 2026 billing"
            " period, shown on your next invoice (reason: service issue; the amount you asked"
            " for). It has been added to your account.",
        ),
        (
            "book_appointment",
            f"A technician visit on {WINDOW} (Evening drops)",
            {"window": WINDOW},
            f"All set: your technician visit is booked for {WINDOW}, your local time. If you"
            " need to move or cancel it, just tell me here.",
        ),
        (
            "reschedule_appointment",
            "Move your technician visit from A to B",
            {"window": WINDOW},
            f"All set: your technician visit is now on {WINDOW}, your local time.",
        ),
        (
            "cancel_appointment",
            "Cancel your technician visit on A",
            {"window": WINDOW},
            f"All set: your technician visit on {WINDOW} is cancelled.",
        ),
        (
            "change_plan",
            "Change your plan from Fiber 300 ($45.00 a month) to Fiber 1 Gig ($65.00 a month)",
            {"effective_on": "November 9, 2026"},
            "All set: your plan has been changed from Fiber 300 ($45.00 a month) to Fiber 1"
            " Gig ($65.00 a month), effective November 9, 2026.",
        ),
        # Without the backoffice's details, only the stored summary is repeated.
        (
            "book_appointment",
            "A technician visit on X (y)",
            None,
            "All set: A technician visit on X (y).",
        ),
    ],
)
def test_executed_requests_get_a_friendly_message_from_stored_facts(
    action: str, summary: str, data: dict[str, Any] | None, expected: str
) -> None:
    assert outcome_text(_executed(action, summary, data)) == expected
