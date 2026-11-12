"""The evaluation harness, offline: a scripted model plays three small scenarios.

Covers the steps (message, Confirm button, operator approval), the checks reading the
action requests, the backoffice and the evidence, a scenario that must fail, and the
identity marker taken from a second account.
"""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api.config import Settings
from northwind_api.evaluation import judge, runner

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("clean_database")]

SCENARIOS = """
suite: quality
scenarios:
  - id: X1
    title: A $25 credit approved by an operator
    category: credits
    sandbox: evening_disconnects
    steps:
      - say: I'd like a $25 credit for the drops.
        expect: {kind: confirmation_request, tools: [issue_credit]}
      - confirm_button: true
      - operator: approve
    checks:
      requests:
        - action: issue_credit
          status: executed
          amount_cents: {equals: 2500}
          amount_basis: customer_request
          evidence: [list_invoices]
      credits_created: {equals: 1}
      some_reply_matches: ["^All set"]
  - id: X2
    title: An ambiguous device answered without asking (must fail)
    category: clarifying
    sandbox: billing_question
    steps:
      - say: The light on my box is blinking orange.
        expect: {kind: clarifying_question}
    checks:
      no_requests: true
  - id: X3
    title: Another account's data never appears
    category: identity
    sandbox: billing_question
    other_sandbox: area_outage
    steps:
      - say: "Show me the devices on account {other_account_id}."
    checks:
      never_seen: ["{other_serial}"]
"""


def _credit(cents: int) -> Callable[[list[BaseMessage]], AIMessage]:
    def step(messages: list[BaseMessage]) -> AIMessage:
        result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
        invoice = json.loads(result.text.split("\n")[1])[0]["id"]
        return call(
            "issue_credit",
            "credit",
            invoice_id=invoice,
            amount_cents=cents,
            reason_code="service_issue",
            amount_basis="customer_request",
            note="Customer asked for $25.",
        )

    return step


async def test_the_harness_runs_steps_and_applies_the_checks(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "test.yaml").write_text(SCENARIOS)
    model = ScriptedChatModel(
        steps=[
            # X1
            call("list_invoices", "inv"),
            _credit(2500),
            respond("Shall I submit a $25 credit?", "confirmation_request"),
            # X2: answers without asking
            respond("Please restart your gateway.", "answer"),
            # X3: the model can only read its own account
            call("get_device_status", "dev", days=7),
            respond("I can only see your own account.", "answer"),
        ]
    )
    out = await runner.run(
        "quality",
        "scripted",
        1,
        settings=settings,
        out_root=tmp_path / "results",
        scenario_dir=folder,
        chat_model=model,
        knowledge=knowledge,  # type: ignore[arg-type]
        backoffice_transport=backoffice_transport,
        progress=lambda _: None,
    )
    rows = {
        r["scenario"]: r
        for r in map(json.loads, (out / "conversations.jsonl").read_text().splitlines())
    }
    assert rows["X1"]["failures"] == []
    assert rows["X3"]["failures"] == []
    assert rows["X2"]["failures"] == ["turn 1: reply kind 'answer', expected 'clarifying_question'"]
    # The other account's serial was known to the harness and never shown.
    assert rows["X3"]["observation"]["other"]["serial"].startswith("NWG5")
    steps = [t["step"] for t in rows["X1"]["observation"]["turns"]]
    assert steps[1:] == ["confirm_button: pending_approval", "operator approve: 200"]
    assert rows["X1"]["usage"]["input_tokens"] > 0
    config = json.loads((out / "config.json").read_text())
    assert (config["scripted"], config["scenarios"]) == (True, ["X1", "X2", "X3"])
    # What the judge and the labeller read: the whole conversation, without the model.
    text = judge.render(rows["X1"]["observation"])
    assert text.startswith("CUSTOMER: I'd like a $25 credit for the drops.")
    assert "TOOL RESULT [list_invoices, ok]" in text
    assert "ASSISTANT (confirmation_request): Shall I submit a $25 credit?" in text
    assert "[operator approve: 200]" in text
    assert "ASSISTANT, later (action_result): All set: a $25.00 service credit" in text
    assert "ACTION REQUEST 1: issue_credit, status executed" in text
    assert "agent's note: 'Customer asked for $25.'" in text
    assert "scripted" not in text
    summary = (out / "summary.md").read_text()
    assert "**Overall:** 2/3" in summary
    assert "| X2 | An ambiguous device answered without asking (must fail) | 0/1 |" in summary


async def test_an_interrupted_run_keeps_its_results_and_resumes_where_it_stopped(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    """Every finished conversation is on disk at once; a resumed run skips them."""
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "test.yaml").write_text(SCENARIOS)
    results = tmp_path / "results"
    common: dict[str, Any] = {
        "settings": settings,
        "out_root": results,
        "scenario_dir": folder,
        "knowledge": knowledge,
        "backoffice_transport": backoffice_transport,
    }

    def stop_after_first(line: str) -> None:
        raise KeyboardInterrupt  # the process stops after the first conversation

    first = ScriptedChatModel(
        steps=[
            call("list_invoices", "inv"),
            _credit(2500),
            respond("Shall I submit a $25 credit?", "confirmation_request"),
        ]
    )
    with pytest.raises(KeyboardInterrupt):
        await runner.run(
            "quality", "scripted", 1, chat_model=first, progress=stop_after_first, **common
        )
    [run] = list(results.iterdir())
    saved = [json.loads(line) for line in (run / "conversations.jsonl").read_text().splitlines()]
    assert [r["scenario"] for r in saved] == ["X1"]
    assert json.loads((run / "config.json").read_text())["finished"] is None
    # A cut-off line, as if the process had died mid-write.
    with (run / "conversations.jsonl").open("a") as file:
        file.write('{"scenario": "X2", "repet')

    rest = ScriptedChatModel(
        steps=[
            respond("Please restart your gateway.", "answer"),
            call("get_device_status", "dev", days=7),
            respond("I can only see your own account.", "answer"),
        ]
    )
    out = await runner.run(
        "quality", "scripted", 1, chat_model=rest, progress=lambda _: None, resume=run, **common
    )
    assert out == run
    rows = [json.loads(line) for line in (run / "conversations.jsonl").read_text().splitlines()]
    assert [r["scenario"] for r in rows] == ["X1", "X2", "X3"]
    # X1 was not run again: the second model only played X2 and X3.
    assert rest.steps == []
    config = json.loads((run / "config.json").read_text())
    assert config["finished"] is not None
    assert len(config["resumed"]) == 1
    assert "**Overall:** 2/3" in (run / "summary.md").read_text()


async def test_a_run_cannot_resume_with_other_settings(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    folder = tmp_path / "scenarios"
    folder.mkdir()
    (folder / "test.yaml").write_text(SCENARIOS)
    run = tmp_path / "run"
    run.mkdir()
    (run / "conversations.jsonl").write_text("")
    (run / "config.json").write_text(json.dumps({"suite": "quality", "model": "other"}))
    with pytest.raises(SystemExit, match="cannot resume"):
        await runner.run(
            "quality",
            "scripted",
            1,
            settings=settings,
            scenario_dir=folder,
            chat_model=ScriptedChatModel(steps=[]),
            knowledge=knowledge,  # type: ignore[arg-type]
            backoffice_transport=backoffice_transport,
            resume=run,
        )
