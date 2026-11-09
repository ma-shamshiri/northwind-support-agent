from datetime import date, time
from pathlib import Path

import pytest

from northwind_knowledge.documents import Document, Status
from northwind_knowledge.facts import (
    SerialFormat,
    SystemFacts,
    SystemPlan,
    check_documents,
    money,
    parse_amounts,
    registry,
)

# Small, hand-made system: values differ from the real ones on purpose, so these
# tests exercise the rules, not today's catalogue.
SYSTEM = SystemFacts(
    plans=(
        SystemPlan("fiber-300", "Fiber 300", 300, 300, 4500),
        SystemPlan("fiber-1000", "Fiber 1 Gig", 1000, 1000, 6500),
    ),
    credit_approval_threshold_cents=1000,
    max_single_credit_cents=5000,
    max_credit_cents_per_30_days=10000,
    plan_change_cooldown_days=30,
    min_booking_lead_minutes=120,
    booking_horizon_days=14,
    appointment_windows=((time(8), time(12)), (time(13), time(17))),
    professional_installation_cents=4900,
    invoice_due_days=14,
    sandbox_device_models=("NW-G5",),
    sandbox_serial_formats=(SerialFormat("NW-G5", "NWG5", 7),),
)

# Covers the knowledge-base-wide rules (every plan price and the sandbox device are
# documented), so each test sees only the problems of the document under test.
CATALOGUE_BODY = """# Plans

## Prices

| Plan | Price |
|---|---|
| Fiber 300 | $45 |
| Fiber 1 Gig | $65 |
"""


def _doc(
    body: str,
    *,
    doc_id: str = "doc",
    facts: tuple[str, ...] = (),
    other_amounts: tuple[str, ...] = (),
    applies_to: tuple[str, ...] = (),
    status: Status = Status.CURRENT,
) -> Document:
    return Document(
        id=doc_id,
        title="Title",
        category="plans",
        status=status,
        last_reviewed=date(2026, 10, 1),
        applies_to=applies_to,
        superseded_by="catalogue" if status is Status.SUPERSEDED else None,
        facts=facts,
        other_amounts=other_amounts,
        body=body,
        body_offset=0,
        path=Path(f"{doc_id}.md"),
        source_hash=b"",
    )


CATALOGUE = _doc(
    CATALOGUE_BODY,
    doc_id="catalogue",
    facts=("plan.fiber-300.price", "plan.fiber-1000.price"),
    applies_to=("NW-G5",),
)


def _problems(document: Document) -> list[str]:
    return check_documents([CATALOGUE, document], SYSTEM)


def test_money_spellings() -> None:
    assert money(4500) == ("$45", "$45.00")
    assert money(150) == ("$1.50",)
    assert money(123400) == ("$1,234", "$1,234.00")


def test_parse_amounts() -> None:
    assert parse_amounts("From $45 to $1,234.50, then $0.99.") == [4500, 123450, 99]
    assert parse_amounts("no money here, 45 dollars") == []


def test_registry_spellings() -> None:
    facts = registry(SYSTEM)
    assert facts["plan.fiber-1000.speed"].required == (("1,000 Mbps", "1000 Mbps"),)
    assert facts["appointment.min_lead"].required == (("2 hours",),)
    assert facts["appointment.windows"].required == (
        ("08:00-12:00", "8:00-12:00"),
        ("13:00-17:00", "13:00-17:00"),
    )
    assert facts["credit.approval_threshold"].cents == 1000


def test_consistent_documents_pass() -> None:
    body = "# T\n\n## A\n\nCredits above $10 need approval. Fiber 300 costs $45 a month.\n"
    document = _doc(body, facts=("credit.approval_threshold", "plan.fiber-300.price"))
    assert _problems(document) == []


def test_declared_fact_must_appear_in_body() -> None:
    body = "# T\n\n## A\n\nApproval is needed above $25.\n"
    document = _doc(body, facts=("credit.approval_threshold",), other_amounts=("$25",))
    assert _problems(document) == [
        "doc.md: declares credit.approval_threshold but the body never says '$10'"
    ]


def test_unknown_fact_is_rejected() -> None:
    assert _problems(_doc("# T\n\n## A\n", facts=("plan.fiber-9000.price",))) == [
        "doc.md: declares unknown fact 'plan.fiber-9000.price'"
    ]


def test_undeclared_amount_is_rejected_and_other_amounts_allow_it() -> None:
    body = "# T\n\n## A\n\nA day of service is worth $1.50.\n"
    assert _problems(_doc(body)) == [
        "doc.md: line 5: $1.50 is neither a declared fact nor listed in other_amounts"
    ]
    assert _problems(_doc(body, other_amounts=("$1.50",))) == []


def test_malformed_other_amount_is_rejected() -> None:
    assert _problems(_doc("# T\n\n## A\n", other_amounts=("about 2 dollars",))) == [
        "doc.md: other_amounts entry 'about 2 dollars' must be one amount such as '$4.50'"
    ]


def test_plan_shown_with_another_plans_price_is_rejected() -> None:
    # A swapped price: $65 is a declared fact, so rule 2 accepts it; the line rule
    # names the swap.
    body = "# T\n\n## A\n\nFiber 300 is $65 a month.\n"
    document = _doc(body, facts=("plan.fiber-300.price", "plan.fiber-1000.price"))
    assert _problems(document) == [
        "doc.md: declares plan.fiber-300.price but the body never says '$45'",
        "doc.md: line 5: fiber-300 is shown with another plan's price ($65); its price is $45",
    ]


def test_table_row_must_show_its_plan_price() -> None:
    body = "# T\n\n## A\n\n| Fiber 300 | $1.50 per day |\n"
    problems = _problems(_doc(body, other_amounts=("$1.50",)))
    assert problems == ["doc.md: line 5: table row for fiber-300 does not show its price $45"]
    fixed = "# T\n\n## A\n\n| Fiber 300 | $45 | $1.50 per day |\n"
    assert _problems(_doc(fixed, facts=("plan.fiber-300.price",), other_amounts=("$1.50",))) == []


def test_lines_naming_several_plans_are_not_line_checked() -> None:
    body = "# T\n\n## A\n\nFrom Fiber 300 to Fiber 1 Gig adds $20.\n"
    assert _problems(_doc(body, other_amounts=("$20",))) == []


@pytest.mark.parametrize("name", ["NW-G7", "NW-g5", "NW-G5X"])
def test_unknown_device_is_rejected(name: str) -> None:
    problems = _problems(_doc(f"# T\n\n## A\n\nThe {name} gateway.\n"))
    assert len(problems) == 1
    assert problems[0].startswith(f"doc.md: unknown device {name!r}")


def test_similar_device_names_are_distinct() -> None:
    # NW-G5e is a known device of its own, not a misspelt NW-G5.
    assert _problems(_doc("# T\n\n## A\n\nThe NW-G5e and the NW-G5 differ.\n")) == []


def test_applies_to_must_name_devices_or_plans() -> None:
    document = _doc("# T\n\n## A\n", applies_to=("NW-G5e", "fiber-300", "router"))
    assert _problems(document) == [
        "doc.md: applies_to names 'router', which is neither a known device nor a plan ID"
    ]


def test_superseded_documents_keep_old_values() -> None:
    body = "# T\n\n## A\n\nAgents could issue up to $25. Fiber 300 was $65.\n"
    assert _problems(_doc(body, status=Status.SUPERSEDED)) == []
    # Device names are still checked.
    assert _problems(_doc("# T\n\n## A\n\nNW-G9\n", status=Status.SUPERSEDED)) != []


def test_every_plan_price_and_sandbox_device_must_be_documented() -> None:
    assert check_documents([_doc("# T\n\n## A\n")], SYSTEM) == [
        "no current document states the price of fiber-300",
        "no current document states the price of fiber-1000",
        "no current document applies to the sandbox device NW-G5",
    ]


def test_asymmetric_plan_needs_a_new_fact_form() -> None:
    system = SystemFacts(**{**SYSTEM.__dict__, "plans": (SystemPlan("x", "X", 100, 10, 1),)})
    with pytest.raises(ValueError, match="not symmetric"):
        registry(system)


@pytest.mark.parametrize(
    "line",
    [
        "The serial is `NWG5` followed by seven digits.",
        "Starts with NWG5E and 6 digits.",
        "| Serial | `NWG5E` and six digits | `NWG5` and seven digits |",
        # A full serial number is an example, not a prefix statement.
        "For example NWG50418273.",
    ],
)
def test_serial_prefixes_with_their_digit_count_pass(line: str) -> None:
    assert _problems(_doc(f"# T\n\n## A\n\n{line}\n")) == []


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        # The NW-G5 prefix alone is also the start of every NW-G5e serial.
        ("The serial starts with `NWG5`.", "serial prefix NWG5 must be followed by 'seven digits'"),
        ("NWG5E followed by seven digits.", "serial prefix NWG5E must be followed by 'six digits'"),
        (
            "`NWG5` and six digits, `NWG5E` and six digits.",
            "serial prefix NWG5 must be followed by 'seven digits'",
        ),
    ],
)
def test_serial_prefix_without_its_digit_count_fails(line: str, expected: str) -> None:
    assert _problems(_doc(f"# T\n\n## A\n\n{line}\n")) == [f"doc.md: line 5: {expected}"]


def test_serial_rule_applies_to_superseded_documents() -> None:
    document = _doc("# T\n\n## A\n\nStarts with NWG5.\n", status=Status.SUPERSEDED)
    assert _problems(document) != []
