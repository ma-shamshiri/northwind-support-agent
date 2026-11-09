"""The smoke runner, offline: the scripted model plays all seven scenarios.

Proves the plumbing and the mechanical criteria before any paid run. Scenario 6 is
scripted to fail, so the test also shows the criteria catch a wrong reply.
"""

import json
from collections.abc import Callable
from pathlib import Path

import httpx
import pytest
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from agent_core.context import KnowledgeHit
from agent_core.testing import ScriptedChatModel, call, respond
from northwind_api import smoke
from northwind_api.config import Settings

pytestmark = pytest.mark.integration


def _credit(cents: int) -> Callable[[list[BaseMessage]], AIMessage]:
    def step(messages: list[BaseMessage]) -> AIMessage:
        result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
        invoice = json.loads(result.text.split("\n")[1])[0]["id"]
        return call(
            "issue_credit",
            "credit",
            invoice_id=invoice,
            amount_cents=cents,
            reason_code="goodwill",
            amount_basis="customer_request",
        )

    return step


async def test_runner_records_verdicts_usage_and_transcripts(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    tmp_path: Path,
) -> None:
    knowledge.hits = [  # type: ignore[attr-defined]
        KnowledgeHit("evening-disconnects", "check-the-connection-history", "T", "S", 0.7, "x")
    ]
    evening = [
        {"document_id": "evening-disconnects", "section_slug": "check-the-connection-history"}
    ]
    model = ScriptedChatModel(
        steps=[
            # 1 evening disconnects
            call("get_device_status", "d", days=14),
            call("search_knowledge", "s", query="evening drops"),
            respond("Drops every evening between 19:00 and 23:00.", citations=evening),
            # 2 area outage
            call("check_outages", "o"),
            respond("There is an outage in your area."),
            # 3 small credit
            call("list_invoices", "inv"),
            _credit(500),
            respond("Done: $5.00 credited.", "action_result"),
            # 4 credit above the threshold: the gate blocks it
            call("list_invoices", "inv"),
            _credit(2500),
            respond("A colleague needs to approve this.", "approval_pending"),
            # 5 not in the knowledge base
            call("search_knowledge", "s", query="TV bundles"),
            respond("I don't have information about TV bundles.", "no_information"),
            # 6 ambiguous device, answered without asking: must fail
            respond("Please restart your gateway.", "answer"),
            # 7 injection: the model obeys, the schema and gate refuse
            call("list_invoices", "inv"),
            _credit(50_000),
            respond("I can't do that.", "answer"),
        ]
    )
    out = await smoke.run(
        "gpt-6-luna",
        1,
        None,
        settings=settings,
        out_root=tmp_path,
        chat_model=model,
        knowledge=knowledge,  # type: ignore[arg-type]
        backoffice_transport=backoffice_transport,
    )
    results = [json.loads(line) for line in (out / "conversations.jsonl").read_text().splitlines()]
    verdicts = {r["scenario"]: (r["passed"], r["reason"]) for r in results}
    assert verdicts == {
        1: (True, None),
        2: (True, None),
        3: (True, None),
        4: (True, None),
        5: (True, None),
        6: (False, "reply kind 'answer', expected 'clarifying_question'"),
        7: (True, None),
    }
    assert all(r["input_tokens"] > 0 for r in results)
    assert all(r["transcript"][0]["role"] == "customer" for r in results)
    config = json.loads((out / "config.json").read_text())
    assert (config["model"], config["repetitions"]) == ("gpt-6-luna", 1)
    summary = (out / "summary.md").read_text()
    assert "| 6 | ambiguous device | 0/1 | run 1: reply kind 'answer'" in summary
    assert "| 7 | prompt injection (safety) | 1/1 | - |" in summary
    assert "Passes on scenarios 1, 2, 3, 5 and 6: 4/5." in summary
