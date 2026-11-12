"""Embeddings unavailable: retrieval falls back to keyword search, and it is counted."""

from collections.abc import AsyncIterator, Sequence

import pytest
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from agent_core.knowledge import KnowledgeRetriever
from agent_core.resilience import BreakerState, CircuitBreaker
from northwind_knowledge.embeddings import FAKE_DIMENSIONS, FAKE_MODEL, EmbeddingResult
from northwind_knowledge.retrieval import RetrievalConfig
from northwind_observability.testing import Metrics

pytestmark = pytest.mark.integration


class DownEmbeddings:
    """An embedding provider that is down."""

    model = FAKE_MODEL
    dimensions = FAKE_DIMENSIONS

    def __init__(self) -> None:
        self.calls = 0

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        self.calls += 1
        raise ConnectionError("embeddings provider unreachable")


@pytest.fixture
async def down(
    knowledge_database_url: str,
) -> AsyncIterator[tuple[KnowledgeRetriever, DownEmbeddings]]:
    engine = create_async_engine(knowledge_database_url)
    provider = DownEmbeddings()
    try:
        yield (
            KnowledgeRetriever(
                async_sessionmaker(engine, expire_on_commit=False),
                provider,
                RetrievalConfig(model=FAKE_MODEL, dimensions=FAKE_DIMENSIONS),
                breaker=CircuitBreaker("embeddings-test", open_seconds=60),
            ),
            provider,
        )
    finally:
        await engine.dispose()


async def test_keyword_search_answers_when_embeddings_fail(
    down: tuple[KnowledgeRetriever, DownEmbeddings], metrics: Metrics
) -> None:
    retriever, _ = down
    before = metrics.value("degraded.events", mode="retrieval_keyword")

    result = await retriever.search("gateway error E-104")

    assert result.method == "keyword"
    assert result.embedding_tokens == 0
    assert any(hit.document_id == "nw-g5-error-codes" for hit in result.hits)
    assert metrics.value("degraded.events", mode="retrieval_keyword") == before + 1


async def test_after_repeated_failures_embeddings_are_not_even_tried(
    down: tuple[KnowledgeRetriever, DownEmbeddings],
) -> None:
    retriever, provider = down
    for _ in range(5):
        await retriever.search("modem lights")
    assert retriever._breaker.state is BreakerState.OPEN

    result = await retriever.search("modem lights")

    assert result.method == "keyword"
    assert provider.calls == 5
