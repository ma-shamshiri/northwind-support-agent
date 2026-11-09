"""Fixtures for agent_core unit tests: no database, no network, no backoffice.

The offline backoffice fails any test that reaches it, so graph tests here prove that
a path (an invalid call, a forced reply) never touched business systems.
"""

import uuid
from collections.abc import Callable

import httpx
import pytest
from pydantic import SecretStr

from agent_core.backoffice import BackofficeClient
from agent_core.context import AgentContext, KnowledgeHit, KnowledgeResult


class FakeKnowledge:
    """Returns `hits` for every query and records the queries."""

    def __init__(self) -> None:
        self.hits: list[KnowledgeHit] = []
        self.queries: list[str] = []

    async def search(self, query: str) -> KnowledgeResult:
        self.queries.append(query)
        return KnowledgeResult(hits=list(self.hits), embedding_tokens=len(query.split()))


class NoHandoffs:
    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str:
        raise AssertionError("no handoff expected")


def _unreachable(request: httpx.Request) -> httpx.Response:
    raise AssertionError(f"the backoffice must not be called: {request.method} {request.url}")


@pytest.fixture
def knowledge() -> FakeKnowledge:
    return FakeKnowledge()


@pytest.fixture
def offline_context(knowledge: FakeKnowledge) -> Callable[[], AgentContext]:
    """A context whose backoffice fails the test if any request reaches it."""

    def build() -> AgentContext:
        http = httpx.AsyncClient(
            transport=httpx.MockTransport(_unreachable), base_url="http://backoffice.test"
        )
        return AgentContext(
            thread_id=uuid.uuid4(),
            account_id=uuid.uuid4(),
            backoffice=BackofficeClient(http, SecretStr("agent-token-not-real-0123456789")),
            knowledge=knowledge,
            handoffs=NoHandoffs(),
        )

    return build
