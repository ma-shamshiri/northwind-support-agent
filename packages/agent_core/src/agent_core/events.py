"""What a running turn reports before it ends: tool activity and reply text.

The graph's nodes emit these through LangGraph's stream writer (`Agent.stream`). They
are for display only: the stored, validated reply at the end of the turn is the
record, and a client replaces whatever it showed from these events with it.

The reply is the `reply` argument of the `respond` tool call, so the model streams it
as partial JSON. `ReplyStream` re-parses the arguments received so far after every
chunk and emits only the text that extends what was already sent. Kind and citations
are never streamed: they are validated in `finalize` first.
"""

import logging
from dataclasses import dataclass

from langchain_core.utils.json import parse_partial_json

from agent_core.tools import TOOLS

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ToolActivity:
    label: str


@dataclass(frozen=True)
class ReplyDelta:
    text: str


AgentEvent = ToolActivity | ReplyDelta

# Customer-facing labels: never the tool name or its arguments.
TOOL_LABELS: dict[str, str] = {
    "search_knowledge": "Searching our help articles",
    "get_account_summary": "Looking up your account",
    "list_plans": "Checking our plans",
    "get_device_status": "Checking your connection history",
    "check_outages": "Checking for outages in your area",
    "calculate_outage_credit": "Working out an outage credit",
    "list_invoices": "Looking at your invoices",
    "list_credits": "Checking credits on your account",
    "list_appointments": "Checking your appointments",
    "find_appointment_slots": "Finding available appointment times",
    # Proposals only prepare a request for the customer to confirm (milestone B).
    "book_appointment": "Preparing the booking",
    "reschedule_appointment": "Preparing the new appointment time",
    "cancel_appointment": "Preparing the cancellation",
    "issue_credit": "Preparing the credit",
    "change_plan": "Preparing the plan change",
    "confirm_action": "Carrying out your request",
    "decline_action": "Withdrawing the request",
    "request_human_handoff": "Recording your case for a colleague",
}
DEFAULT_LABEL = "Working on it"


def activity(tool_name: str) -> ToolActivity:
    if tool_name not in TOOLS:
        logger.warning("no activity label for an unknown tool")
    return ToolActivity(TOOL_LABELS.get(tool_name, DEFAULT_LABEL))


def _is_high_surrogate(char: str) -> bool:
    return "\ud800" <= char <= "\udbff"


class ReplyStream:
    """Reply text deltas from the growing arguments of one `respond` call."""

    def __init__(self) -> None:
        self._sent = ""
        self._stalled = False

    def feed(self, arguments: str) -> str:
        """The new reply text, given all of the call's arguments received so far."""
        if self._stalled:
            return ""
        try:
            parsed = parse_partial_json(arguments)
        except ValueError:
            # Some prefixes (such as nothing at all) raise instead of returning None.
            return ""
        reply = parsed.get("reply") if isinstance(parsed, dict) else None
        if not isinstance(reply, str):
            # Not there yet, or a chunk ended inside an escape sequence such as \u00.
            return ""
        if reply and _is_high_surrogate(reply[-1]):
            # Half of an escaped surrogate pair (\ud83d of 😀): wait for the
            # other half, or the joined character would not extend the text sent.
            reply = reply[:-1]
        if not reply.startswith(self._sent):
            # Should not happen with valid JSON. Stop streaming rather than send text
            # that contradicts what is on screen; the final reply still arrives.
            logger.warning("streamed reply text diverged; streaming stopped for this reply")
            self._stalled = True
            return ""
        delta = reply[len(self._sent) :]
        self._sent = reply
        return delta
