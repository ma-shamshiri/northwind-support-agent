"""The real knowledge base checked against the real backoffice and agent policy.

These tests import the backoffice and agent core (dev dependencies of the workspace);
the knowledge package itself does not depend on them.
"""

import re
import shutil
from datetime import UTC, datetime
from pathlib import Path

import pytest

from agent_core.policy import CREDIT_APPROVAL_THRESHOLD_CENTS
from northwind_backoffice import scenarios
from northwind_backoffice.catalogue import PLAN_CATALOGUE
from northwind_knowledge.cli import main
from northwind_knowledge.documents import Status, load_documents
from northwind_knowledge.facts import KNOWLEDGE_ONLY_SERIALS, SerialFormat, check_documents
from northwind_knowledge.system_facts import load_system_facts

KNOWLEDGE_BASE = Path(__file__).resolve().parents[4] / "knowledge_base"


def test_system_facts_come_from_the_backoffice_and_policy() -> None:
    system = load_system_facts()
    assert [(p.id, p.monthly_price_cents) for p in system.plans] == [
        (p.id, p.monthly_price_cents) for p in PLAN_CATALOGUE
    ]
    assert system.credit_approval_threshold_cents == CREDIT_APPROVAL_THRESHOLD_CENTS
    # Extracted from scenarios.MODEM_MODEL ("Northwind NW-G5 gateway").
    assert system.sandbox_device_models == ("NW-G5",)


def test_serial_formats_tell_the_two_gateways_apart() -> None:
    # A real sandbox serial must match the NW-G5 format and not the NW-G5e one.
    serial = (
        scenarios.build(
            scenarios.Scenario.BILLING_QUESTION,
            datetime.now(UTC),
            {p.id: p.monthly_price_cents for p in PLAN_CATALOGUE},
        )
        .devices[0]
        .serial_number
    )
    (sandbox,) = load_system_facts().sandbox_serial_formats
    (older,) = KNOWLEDGE_ONLY_SERIALS
    assert (sandbox.model, older.model) == ("NW-G5", "NW-G5e")

    def matches(f: SerialFormat) -> bool:
        return re.fullmatch(rf"{f.prefix}\d{{{f.digits}}}", serial) is not None

    assert matches(sandbox)
    assert not matches(older)


def test_knowledge_base_is_consistent_with_the_backoffice() -> None:
    documents = load_documents(KNOWLEDGE_BASE)
    assert check_documents(documents, load_system_facts()) == []


def test_knowledge_base_has_a_superseded_document() -> None:
    # The superseded credit policy is deliberate hard content for retrieval.
    documents = load_documents(KNOWLEDGE_BASE)
    assert any(d.status is Status.SUPERSEDED for d in documents)


def _copy_with_wrong_price(tmp_path: Path) -> Path:
    """A copy of the knowledge base whose catalogue shows Fiber 300 at $49."""
    copy = tmp_path / "knowledge_base"
    shutil.copytree(KNOWLEDGE_BASE, copy)
    catalogue = copy / "plans-catalogue.md"
    text = catalogue.read_text()
    row = next(line for line in text.splitlines() if line.startswith("| Fiber 300 "))
    catalogue.write_text(text.replace(row, row.replace("$45", "$49")))
    return copy


def test_a_contradicting_document_fails(tmp_path: Path) -> None:
    problems = check_documents(
        load_documents(_copy_with_wrong_price(tmp_path)), load_system_facts()
    )

    assert "plans-catalogue.md: declares plan.fiber-300.price but the body never says '$45'" in (
        problems
    )
    assert any("$49 is neither a declared fact" in p for p in problems)
    assert any("table row for fiber-300 does not show its price $45" in p for p in problems)


def test_validate_command(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert main(["validate", "--knowledge-base", str(KNOWLEDGE_BASE)]) == 0
    assert "documents valid and consistent with the backoffice" in capsys.readouterr().out

    assert main(["validate", "--knowledge-base", str(_copy_with_wrong_price(tmp_path))]) == 1
    assert "table row for fiber-300 does not show its price $45" in capsys.readouterr().err


def test_outage_credit_per_day_amounts_match_the_agents_calculation() -> None:
    """The agent calculates outage credits in code (agent_core.credits); the table in
    outage-credits.md must say the same for every plan."""
    from agent_core.credits import per_day_cents

    text = (KNOWLEDGE_BASE / "outage-credits.md").read_text("utf-8")
    rows = dict(re.findall(r"^\| (Fiber [^|]+?) \| \$\d+ \| \$(\d+\.\d\d) \|$", text, re.M))
    assert {
        p.name: f"{per_day_cents(p.monthly_price_cents) / 100:.2f}" for p in PLAN_CATALOGUE
    } == (rows)
