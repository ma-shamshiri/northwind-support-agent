"""Per-run context for the agent: who the customer is and how to reach the systems.

The identity rule (implementation plan, section 2) lives here: `account_id` is set by
the API from the authenticated session's user row. It reaches the tools only through
this context, never through a tool argument, so nothing the model writes can change
which account a tool reads or modifies. LangGraph passes this object to every node as
the run's `context` (from checkpoint 4); it is not part of the checkpointed state.
"""

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any, Protocol

from agent_core.backoffice import BackofficeClient


@dataclass(frozen=True)
class KnowledgeHit:
    """One retrieved knowledge-base section, as the agent sees and cites it."""

    document_id: str
    section_slug: str
    title: str
    section: str
    score: float
    text: str


@dataclass(frozen=True)
class KnowledgeResult:
    hits: list[KnowledgeHit]
    # Tokens the query embedding cost, for the run's cost report.
    embedding_tokens: int
    # How the hits were found ("vector", "keyword"), for telemetry; None if unknown.
    method: str | None = None


class KnowledgeSearch(Protocol):
    async def search(self, query: str) -> KnowledgeResult: ...


class ModelCallRefusedError(Exception):
    """A model call was not made: a token budget is used up or spending is paused.
    `reason` is a code for logs and the turn record, never shown as is."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class ModelBudget(Protocol):
    """Asked before every model call, told after it (the API's limits.py): token
    budgets and the daily spending kill switch. `before_call` raises
    ModelCallRefusedError to stop the call."""

    async def before_call(self) -> None: ...

    async def after_call(self, tokens: int, cost_usd: float) -> None: ...


class HandoffRecorder(Protocol):
    """Stores a request for a human with a case summary; returns a case reference.
    Recording the same (thread, tool call) twice must return the same reference."""

    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str: ...


@dataclass(frozen=True)
class ActionView:
    """An action request as the agent sees it (the API's action_requests row)."""

    request_id: uuid.UUID
    action: str
    # Written by code from the arguments and backoffice data, never by the model.
    summary: str
    # The request's status, or "refused" when a confirmation or decline was not
    # accepted (wrong turn, unknown request, no longer waiting).
    status: str
    # What happened, in words that are true by construction: the model relays it.
    message: str
    expires: str | None = None
    # A spoken yes refused because the customer had not heard the read-back: code reads
    # the request (`summary`) again at the end of the reply, and asks again.
    read_again: bool = False


class ActionRequests(Protocol):
    """Action requests of this run's thread, kept by the API (milestone B).

    Writes with consequences are never run by the conversation graph: it proposes them
    here, and they run only after the customer confirms them in a later turn and, when
    policy requires, an operator approves them. The API binds an instance to one turn,
    so `confirm` knows which turn is confirming without the model saying so."""

    async def propose(
        self,
        *,
        call_id: str,
        action: str,
        arguments: dict[str, Any],
        summary: str,
        credit_cents: int | None,
        approval_rule: str | None,
        operator_summary: str | None = None,
        customer_name: str | None = None,
        evidence: list[dict[str, str]] | None = None,
    ) -> ActionView:
        """Stores a proposal; the same call ID twice (a resumed run) is one proposal.
        `evidence` holds tool results the agent read in the conversation, copied by
        code from the checkpoint (never model text), for the operator."""
        ...

    async def confirm(self, request_id: uuid.UUID) -> ActionView:
        """The customer confirmed by message: runs the action now, or queues it for an
        operator. Refused unless the request was proposed in an earlier turn."""
        ...

    async def decline(self, request_id: uuid.UUID) -> ActionView: ...

    async def overview(self) -> list[ActionView]:
        """The thread's recent requests and their current status."""
        ...


@dataclass(frozen=True)
class AgentContext:
    # The API thread ID, which is also the LangGraph thread ID.
    thread_id: uuid.UUID
    # From the authenticated session only. Never from a request body or model output.
    account_id: uuid.UUID
    backoffice: BackofficeClient
    knowledge: KnowledgeSearch
    handoffs: HandoffRecorder
    # Awaited before every write: raises if this run may no longer act, so a process
    # that lost its turn to another one cannot send a write it decided on afterwards
    # (the API's turn lease). None: no check.
    before_write: Callable[[], Awaitable[None]] | None = None
    # None: proposals and confirmations are refused as unavailable (a context without
    # the API, such as some unit tests). The action graph runs without one.
    actions: ActionRequests | None = None
    # Token budgets and the spending kill switch, around every model call. None: no
    # limits (unit tests, evaluation harness).
    budget: ModelBudget | None = None
    # How the customer's message arrived (milestone E): "text" or "voice", from the
    # stored message, which takes it from the caller's credential.
    channel: str = "text"
    # Voice only: written by code when the customer talked over the previous reply,
    # saying what they actually heard, so the model does not assume the rest was said.
    heard_note: str | None = None
