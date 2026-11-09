"""Idempotency keys for the writes the conversation graph runs itself.

From milestone B the only such write is a handoff record: writes with consequences
become action requests and run in the action graph, keyed by the request ID
(agent_core.actions). The policy is applied there and by the API (agent_core.policy).

Idempotency keys come from the LangGraph thread ID and the model's tool-call ID, both
stored in the checkpoint before the tool runs. If the process dies after the backoffice
commits a write but before the result is checkpointed, the resumed tool node sends the
same key and the backoffice replays its stored response: one side effect, never two.
A key is never generated randomly at execution time.

A model that repeats the same write with the same arguments in one turn (typically
after an "unavailable" result) gets the first call's key, so a retry after a timeout
replays instead of, say, issuing a second credit.
"""

import json
import uuid
from collections.abc import Mapping

from agent_core.tools import ToolArgs

# Fixed namespace for uuid5: the same thread and tool call always give the same key.
_KEY_NAMESPACE = uuid.UUID("6f1d3c52-8a0e-4c6b-9f1e-2b7d4a9c0e11")


def idempotency_key(thread_id: uuid.UUID, tool_call_id: str) -> str:
    return str(uuid.uuid5(_KEY_NAMESPACE, f"{thread_id}:{tool_call_id}"))


def write_fingerprint(name: str, args: ToolArgs) -> str:
    """Identifies "the same write with the same arguments" within a turn."""
    return json.dumps({"tool": name, "args": args.model_dump(mode="json")}, sort_keys=True)


def key_for(
    thread_id: uuid.UUID, tool_call_id: str, fingerprint: str, earlier: Mapping[str, str]
) -> str:
    """The key of an identical earlier write in this turn, else this call's own key."""
    return earlier.get(fingerprint) or idempotency_key(thread_id, tool_call_id)
