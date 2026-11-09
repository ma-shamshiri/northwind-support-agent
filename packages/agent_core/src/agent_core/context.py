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
from typing import Protocol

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


class KnowledgeSearch(Protocol):
    async def search(self, query: str) -> KnowledgeResult: ...


class HandoffRecorder(Protocol):
    """Stores a request for a human with a case summary; returns a case reference.
    Recording the same (thread, tool call) twice must return the same reference."""

    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str: ...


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
