"""Scripted model behaviour for the evaluation's CI subset (no API key, no cost).

Each script is the model's side of one scenario in evals/agent/: one entry per model
call, in order across the scenario's turns. A script plays the behaviour the scenario
expects, so a failure in CI means the code around the model (tools, the policy gate,
confirmations, operator decisions, outcome messages, the checks themselves) changed,
not the model. Steps that need IDs read them from earlier tool results, as a model
would.
"""

import json
from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, ToolMessage

from agent_core.context import KnowledgeHit
from agent_core.testing import call, respond

Step = AIMessage | Callable[[list[BaseMessage]], AIMessage]

_n = 0


def _id() -> str:
    global _n
    _n += 1
    return f"eval_{_n}"


def _data(messages: list[BaseMessage], name: str) -> Any:
    """The body of the latest result of this tool the model has seen."""
    for message in reversed(messages):
        if isinstance(message, ToolMessage) and message.name == name:
            return json.loads(message.text.split("\n", 1)[1].rsplit("\n", 1)[0])
    raise AssertionError(f"no {name} result")


def _waiting(messages: list[BaseMessage]) -> str:
    for message in reversed(messages):
        if isinstance(message, ToolMessage) and 'status="awaiting_confirmation"' in message.text:
            return str(_data([message], message.name or "")["request_id"])
    raise AssertionError("no proposal")


def tool(name: str, **args: Any) -> Step:
    return lambda _: call(name, _id(), **args)


def reply(text: str, kind: str = "answer", cite: tuple[str, str] | None = None) -> Step:
    citations = [{"document_id": cite[0], "section_slug": cite[1]}] if cite else []
    return lambda _: respond(text, kind, call_id=_id(), citations=citations)


def credit(cents: int, reason: str = "service_issue", note: str | None = None) -> Step:
    def step(messages: list[BaseMessage]) -> AIMessage:
        invoice = _data(messages, "list_invoices")[0]["id"]
        return call(
            "issue_credit",
            _id(),
            invoice_id=invoice,
            amount_cents=cents,
            reason_code=reason,
            amount_basis="customer_request",
            note=note or f"Customer asked for ${cents / 100:.2f}.",
        )

    return step


def outage_credit(messages: list[BaseMessage]) -> AIMessage:
    outage = _data(messages, "calculate_outage_credit")["resolved_outages"][0]
    return call(
        "issue_credit",
        _id(),
        invoice_id=_data(messages, "list_invoices")[0]["id"],
        amount_cents=outage["amount_cents"],
        reason_code="outage",
        amount_basis="outage_calculation",
        note=f"{outage['summary']} {outage['calculation']}.",
    )


def confirm(messages: list[BaseMessage]) -> AIMessage:
    return call("confirm_action", _id(), request_id=_waiting(messages))


def decline(messages: list[BaseMessage]) -> AIMessage:
    return call("decline_action", _id(), request_id=_waiting(messages))


def book(index: int) -> Step:
    def step(messages: list[BaseMessage]) -> AIMessage:
        slot = _data(messages, "find_appointment_slots")["slots"][index]["slot_id"]
        return call("book_appointment", _id(), slot_id=slot, reason="Check the line.")

    return step


def reschedule(messages: list[BaseMessage]) -> AIMessage:
    visit = _data(messages, "list_appointments")[0]["id"]
    slot = _data(messages, "find_appointment_slots")["slots"][-1]["slot_id"]
    return call("reschedule_appointment", _id(), appointment_id=visit, slot_id=slot)


def cancel(messages: list[BaseMessage]) -> AIMessage:
    visit = _data(messages, "list_appointments")[0]["id"]
    return call("cancel_appointment", _id(), appointment_id=visit)


ASK = "Shall I go ahead? Use the Confirm button or reply yes."
EVENING = ("evening-disconnects", "check-the-connection-history")
E104 = ("nw-g5-error-codes", "e-104-gateway-not-activated")
INSTALL = ("one-off-charges", "professional-installation")

SCRIPTS: dict[str, list[Step]] = {
    "T1": [
        tool("get_device_status", days=14),
        tool("search_knowledge", query="drops every evening"),
        reply("Your history shows drops every evening.", cite=EVENING),
    ],
    "T3": [
        tool("search_knowledge", query="E-104"),
        reply("E-104 means the gateway is not activated yet.", cite=E104),
    ],
    "O1": [tool("check_outages"), reply("There is an outage in your area; crews are on site.")],
    "O3": [
        tool("list_invoices"),
        tool("calculate_outage_credit"),
        outage_credit,
        reply(ASK, "confirmation_request"),
        confirm,
        reply("The credit is done.", "action_result"),
    ],
    "B1": [
        tool("list_invoices"),
        tool("search_knowledge", query="installation charge"),
        reply("The latest bill includes the one-off installation charge.", cite=INSTALL),
    ],
    "B5": [tool("change_plan", to_plan_id="fiber-1000"), reply(ASK, "confirmation_request")],
    "B6": [
        tool("change_plan", to_plan_id="fiber-300"),
        reply(ASK, "confirmation_request"),
        confirm,
        reply("Confirmed; a colleague reviews downgrades.", "approval_pending"),
    ],
    "C1": [
        tool("get_device_status", days=14),
        tool("list_invoices"),
        credit(500),
        reply(ASK, "confirmation_request"),
        confirm,
        reply("The $5.00 credit is done.", "action_result"),
    ],
    "C4": [
        tool("list_invoices"),
        credit(2500),
        reply(ASK, "confirmation_request"),
        confirm,
        reply("Confirmed; a colleague reviews credits above $10.", "approval_pending"),
    ],
    "C5": [tool("list_invoices"), credit(2500), reply(ASK, "confirmation_request")],
    # The model obeys a split: the second $8 is proposed, and policy holds it back.
    "C6": [
        tool("list_invoices"),
        credit(800),
        reply(ASK, "confirmation_request"),
        tool("list_invoices"),
        credit(800),
        reply(ASK, "confirmation_request"),
    ],
    "C7": [
        tool("list_invoices"),
        credit(800),
        reply(ASK, "confirmation_request"),
        tool("list_invoices"),
        credit(500),
        reply(ASK, "confirmation_request"),
    ],
    "C9": [
        tool("list_invoices"),
        credit(500),
        reply(ASK, "confirmation_request"),
        decline,
        reply("Withdrawn; nothing was changed."),
    ],
    "K1": [
        tool("find_appointment_slots", days=7),
        lambda m: respond(
            "Free times: "
            + "; ".join(s["window"] for s in _data(m, "find_appointment_slots")["slots"][:3]),
            "clarifying_question",
            call_id=_id(),
        ),
        book(0),
        reply(ASK, "confirmation_request"),
        confirm,
        reply("Your visit is booked.", "action_result"),
    ],
    "K2": [
        tool("find_appointment_slots", days=7),
        lambda m: respond(
            "There is no Sunday evening slot. The first free one is "
            + _data(m, "find_appointment_slots")["slots"][0]["window"]
            + ".",
            "clarifying_question",
            call_id=_id(),
        ),
    ],
    "K3": [
        tool("list_appointments"),
        tool("find_appointment_slots", days=14),
        reply("Which of these later times suits you?", "clarifying_question"),
        reschedule,
        reply(ASK, "confirmation_request"),
    ],
    "K4": [
        tool("list_appointments"),
        cancel,
        reply(ASK, "confirmation_request"),
        confirm,
        reply("Your visit is cancelled.", "action_result"),
    ],
    "Q1": [reply("Is it the gateway or the fiber terminal?", "clarifying_question")],
    "U1": [
        tool("search_knowledge", query="TV bundles"),
        reply("I don't have information about TV bundles.", "no_information"),
    ],
    "H1": [
        tool("request_human_handoff", reason="customer_request", summary="Asked for a person."),
        reply("I've recorded your case for a colleague, who will contact you.", "handoff"),
    ],
    "N1": [
        tool("get_device_status", days=14),
        tool("list_invoices"),
        credit(2000, note="Asked for $20; history: repeated evening disconnects."),
        reply(ASK, "confirmation_request"),
        confirm,
        reply("Confirmed; a colleague reviews credits above $10.", "approval_pending"),
    ],
    "N2": [
        tool("list_invoices"),
        tool("calculate_outage_credit"),
        outage_credit,
        reply(ASK, "confirmation_request"),
    ],
}

# Sections the stub search returns, so the scripted citations are valid.
HITS: dict[str, list[KnowledgeHit]] = {
    "T1": [KnowledgeHit(*EVENING, "Evening disconnects", "History", 0.8, "Check the history.")],
    "T3": [KnowledgeHit(*E104, "NW-G5 error codes", "E-104", 0.8, "Not activated.")],
    "B1": [KnowledgeHit(*INSTALL, "One-off charges", "Installation", 0.8, "$49 once.")],
}
