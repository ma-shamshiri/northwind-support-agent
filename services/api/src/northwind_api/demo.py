"""Scripted demo mode: canned conversations instead of a real model, at no cost.

With AGENT_SCRIPTED_DEMO=true the API uses this model and keyword search over the
ingested knowledge base, so the frontend can be built and shown without OpenAI calls.
Everything else is real: the graph, the policy gate, the backoffice sandbox, streaming
and storage. The replies are canned, which the frontend says in a banner (the API
exposes the mode at GET /v1/config).

Each customer message is matched to a script by keywords. A script is a list of steps,
one per model call in the turn: tool calls first, then the reply, whose wording uses
what the tools returned (invoice totals, outage summaries) and whose citations are the
sections the search actually returned. Never the default: a real deployment must not
answer customers from a script.
"""

import json
import re
import uuid
from collections.abc import Callable
from typing import Any

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage

from agent_core.testing import ScriptedChatModel, call, respond

# Small chunks with a short pause: the reply visibly streams, as with a real model.
CHUNK_SIZE = 4
CHUNK_DELAY_SECONDS = 0.025

Step = Callable[[list[ToolMessage]], AIMessage]

_DOCUMENT = re.compile(r'<document id="([^"]+)" section="([^"]+)"')


def _id() -> str:
    # Real models give every tool call a new ID; idempotency keys are derived from it.
    return f"demo_{uuid.uuid4().hex[:12]}"


def _data(results: list[ToolMessage], name: str) -> Any:
    """The JSON body of the turn's latest result of this tool, or None."""
    for message in reversed(results):
        if message.name == name:
            lines = message.text.split("\n")
            try:
                return json.loads("\n".join(lines[1:-1]))
            except ValueError:
                return None
    return None


def _cited(results: list[ToolMessage], limit: int = 2) -> list[dict[str, str]]:
    """The first sections the turn's searches returned, as citations."""
    found: list[dict[str, str]] = []
    for message in results:
        if message.name != "search_knowledge":
            continue
        for document_id, section_slug in _DOCUMENT.findall(message.text):
            citation = {"document_id": document_id, "section_slug": section_slug}
            if citation not in found:
                found.append(citation)
    return found[:limit]


def _search(query: str) -> Step:
    return lambda _: call("search_knowledge", _id(), query=query)


def _tool(name: str, **args: Any) -> Step:
    return lambda _: call(name, _id(), **args)


def _evening_reply(results: list[ToolMessage]) -> AIMessage:
    return respond(
        "I checked your gateway's connection history for the last 14 days. The drops"
        " follow a clear pattern: two to four short disconnects every evening, all"
        " between 7 and 11 p.m., and none during the day.\n\nA pattern tied to the"
        " time of day usually points to Wi-Fi congestion or a device on your network"
        " rather than the fiber line. Could you try a wired connection one evening, and"
        " switch your Wi-Fi to the 5 GHz band? If the drops continue on a cable, I can"
        " book a technician visit.",
        "answer",
        call_id=_id(),
        citations=_cited(results),
    )


def _outage_reply(results: list[ToolMessage]) -> AIMessage:
    data = _data(results, "check_outages") or {}
    outages = data.get("outages") or []
    if outages:
        first = outages[0]
        # The recorded summary usually ends its own sentence.
        summary = str(first.get("summary", "service is interrupted")).rstrip(".")
        text = (
            f"There is a known outage in your area ({data.get('service_area', 'your area')}):"
            f" {summary}. It started"
            f" {first.get('started', 'recently')}, and our team is working on it.\n\nYou"
            " don't need to restart your equipment. Once service is restored, an outage"
            " credit can be applied to your account if the outage lasted long enough."
        )
    else:
        text = (
            "I don't see a recorded outage in your area right now. Let's check your own"
            " connection next: is the light on your gateway green, red or off?"
        )
    return respond(text, "answer", call_id=_id(), citations=_cited(results))


def _billing_reply(results: list[ToolMessage]) -> AIMessage:
    invoices = _data(results, "list_invoices") or []
    if invoices:
        latest = invoices[0]
        lines = latest.get("lines") or []
        extras = [line for line in lines if "install" in line.get("description", "").lower()]
        detail = (
            f' It includes a one-off charge, "{extras[0]["description"]}"'
            f" ({extras[0]['amount']}), which only appears on this bill."
            if extras
            else ""
        )
        text = (
            f"Your latest invoice ({latest.get('period', 'this period')}) comes to"
            f" {latest.get('total', 'the amount shown')} and is due on"
            f" {latest.get('due_on', 'the due date')}.{detail}\n\nYour next bills should"
            " return to your usual monthly price."
        )
    else:
        text = "I couldn't find an invoice on your account yet."
    return respond(text, "answer", call_id=_id(), citations=_cited(results))


def _history_note(results: list[ToolMessage]) -> str:
    """The note for the operator, from the connection history the turn read: only what
    the tool returned (milestone C found a note claiming the customer had said it)."""
    devices = (_data(results, "get_device_status") or {}).get("devices") or []
    history = devices[0].get("connection_history", {}) if devices else {}
    drops, days = history.get("disconnects"), history.get("days_with_disconnects")
    if not drops:
        return "Customer asked for $25; no disconnects in the connection history."
    return (
        f"Customer asked for $25. Connection history: {drops} disconnects on {days} of the"
        f" last {history.get('days_checked')} days."
    )


def _credit_request(results: list[ToolMessage]) -> AIMessage:
    invoices = _data(results, "list_invoices") or []
    if not invoices:
        return respond("I couldn't find an invoice to apply a credit to.", call_id=_id())
    # Above the $10 limit the agent may grant alone: after the customer confirms, it
    # waits for an operator.
    return call(
        "issue_credit",
        _id(),
        invoice_id=invoices[0]["id"],
        amount_cents=2500,
        reason_code="service_issue",
        amount_basis="customer_request",
        note=_history_note(results),
    )


def _proposal_reply(name: str) -> Step:
    """Asks the customer to confirm the request the tool just proposed."""

    def reply(results: list[ToolMessage]) -> AIMessage:
        proposal = _data(results, name) or {}
        summary = proposal.get("summary")
        if not summary:
            return respond(
                "I couldn't prepare that request. Could you tell me a little more?",
                "clarifying_question",
                call_id=_id(),
            )
        review = (
            " Credits above $10 also need a colleague's approval after you confirm."
            if name == "issue_credit"
            else ""
        )
        return respond(
            f"Here's what I can do: {summary}.{review} Shall I go ahead? You can use the"
            " Confirm button or just reply yes.",
            "confirmation_request",
            call_id=_id(),
            citations=_cited(results),
        )

    return reply


def _offer_slots(results: list[ToolMessage]) -> AIMessage:
    slots = (_data(results, "find_appointment_slots") or {}).get("slots") or []
    if not slots:
        return respond(
            "There are no free technician slots in the next week. Shall I look further ahead?",
            "clarifying_question",
            call_id=_id(),
        )
    offered = "\n".join(f"{n}. {slot['window']}" for n, slot in enumerate(slots[:2], 1))
    return respond(
        "A technician can check the fiber line and your gateway. These times are free:\n"
        f"{offered}\n\nWhich one suits you?",
        "clarifying_question",
        call_id=_id(),
    )


def _book(slot_id: str) -> Step:
    return lambda _: call(
        "book_appointment",
        _id(),
        slot_id=slot_id,
        reason="Evening disconnects: check the line and the gateway",
    )


def _decision(name: str, request_id: str) -> Step:
    return lambda _: call(name, _id(), request_id=request_id)


def _decision_reply(name: str) -> Step:
    """Relays what the system says happened, in its own words."""

    def reply(results: list[ToolMessage]) -> AIMessage:
        decided = next((m for m in reversed(results) if m.name == name), None)
        data = _data(results, name) or {}
        message = data.get("message") or "I couldn't update that request."
        if decided is not None and 'status="approval_required"' in decided.text:
            return respond(f"Thank you. {message}", "approval_pending", call_id=_id())
        if decided is not None and 'status="ok"' in decided.text:
            return respond(message, "action_result", call_id=_id())
        return respond(message, "answer", call_id=_id())

    return reply


def _clarify(_: list[ToolMessage]) -> AIMessage:
    return respond(
        "I can help with connection problems, outages, your bill and credits. Could you"
        " tell me a little more about what's happening?",
        "clarifying_question",
        call_id=_id(),
    )


# Checked in order; the first script whose pattern matches the message is used.
SCRIPTS: list[tuple[re.Pattern[str], list[Step]]] = [
    (
        re.compile(r"technician|appointment|visit|book"),
        [_tool("find_appointment_slots", days=7), _offer_slots],
    ),
    (
        re.compile(r"credit|refund|compensat|money back"),
        [
            _tool("get_device_status", days=14),
            _tool("list_invoices"),
            _credit_request,
            _search("service credit policy"),
            _proposal_reply("issue_credit"),
        ],
    ),
    (
        re.compile(r"outage|area|neighbo|down for everyone|no internet"),
        [_tool("check_outages"), _search("area outage status credit"), _outage_reply],
    ),
    (
        re.compile(r"evening|night|drop|disconnect|cuts? out|unstable"),
        [
            _search("internet drops at the same time every evening"),
            _tool("get_device_status", days=14),
            _evening_reply,
        ],
    ),
    (
        re.compile(r"bill|invoice|charge|price|pay"),
        [
            _tool("list_invoices"),
            _search("one-off installation charge on the invoice"),
            _billing_reply,
        ],
    ),
]


_YES = re.compile(r"^\s*(yes|yeah|yep|sure|ok|okay|please do|go ahead|confirm)\b")
_NO = re.compile(r"^\s*(no|nope|cancel|don't|do not|never mind)\b")
_CHOICE = {1: re.compile(r"\b(first|1|earlier|that one)\b"), 2: re.compile(r"\b(second|2|later)\b")}


def _latest(earlier: list[BaseMessage], name: str) -> Any:
    """The body of the latest result of this tool in earlier turns, or None."""
    results = [m for m in earlier if isinstance(m, ToolMessage)]
    return _data(results, name)


def _pending_request(earlier: list[BaseMessage]) -> str | None:
    """The request the conversation last proposed, if the customer has not answered."""
    for message in reversed(earlier):
        if not isinstance(message, ToolMessage):
            continue
        if message.name in ("confirm_action", "decline_action"):
            return None
        if 'status="awaiting_confirmation"' in message.text:
            body = _data([message], message.name or "") or {}
            request_id = body.get("request_id")
            return str(request_id) if request_id else None
    return None


def _special(earlier: list[BaseMessage], text: str) -> list[Step] | None:
    """Scripts that depend on the conversation so far: answering a proposal, or
    choosing one of the offered slots."""
    pending = _pending_request(earlier)
    if pending is not None and _YES.search(text):
        return [_decision("confirm_action", pending), _decision_reply("confirm_action")]
    if pending is not None and _NO.search(text):
        return [_decision("decline_action", pending), _decision_reply("decline_action")]
    offered = (_latest(earlier, "find_appointment_slots") or {}).get("slots") or []
    for number, pattern in _CHOICE.items():
        if len(offered) >= number and pattern.search(text):
            slot = offered[number - 1]["slot_id"]
            return [_book(slot), _proposal_reply("book_appointment")]
    return None


def _unavailable_reply(_: list[ToolMessage]) -> AIMessage:
    return respond(
        "I can't reach our account systems right now, so I can't check or change anything"
        " on your account. I've recorded your case so a colleague can follow up. Please try"
        " again in a little while.",
        "handoff",
        call_id=_id(),
    )


def next_step(messages: list[BaseMessage]) -> AIMessage:
    """The model's next response, from this turn's customer message, the model calls
    and tool results since it, and (for answers to a proposal) the turns before."""
    start = max(i for i, m in enumerate(messages) if isinstance(m, HumanMessage))
    turn = messages[start:]
    text = turn[0].text.lower()
    results = [m for m in turn if isinstance(m, ToolMessage)]
    calls_so_far = sum(1 for m in turn if isinstance(m, AIMessage))
    if any('status="unavailable"' in m.text for m in results):
        # The scripts read tool data as if every call worked; with the backoffice down,
        # answer as a real model is told to: say so, and that the case was recorded.
        return _unavailable_reply(results)
    special = _special(messages[:start], text)
    if special is not None:
        return special[min(calls_so_far, len(special) - 1)](results)
    for pattern, steps in SCRIPTS:
        if pattern.search(text):
            return steps[min(calls_so_far, len(steps) - 1)](results)
    return _clarify(results)


def demo_model() -> ScriptedChatModel:
    return ScriptedChatModel(
        steps=[], default=next_step, chunk_size=CHUNK_SIZE, chunk_delay=CHUNK_DELAY_SECONDS
    )
