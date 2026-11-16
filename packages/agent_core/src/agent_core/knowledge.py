"""Knowledge search for the agent: M4's default retrieval (ADR 0003) behind KnowledgeSearch.

Vector search over the configured embedding model and dimensions, which must match
what ingestion stored (`RetrievalConfig` defaults: text-embedding-3-large at 1536).
Tests pass the fake embedding provider and its config instead.

Degraded mode (milestone D): if the query cannot be embedded (the provider fails,
times out, its breaker is open, or the turn has no time left), keyword search answers
instead. M4 measured it below vector search (ADR 0003), so it is worse, not wrong,
and every such search is counted (`degraded.events`, mode `retrieval_keyword`).
"""

import asyncio
import logging

from opentelemetry.trace import SpanKind
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core.context import KnowledgeHit, KnowledgeResult
from agent_core.resilience import (
    CircuitBreaker,
    CircuitOpenError,
    DeadlineExceededError,
    call_timeout,
)
from agent_core.telemetry import tracer
from northwind_knowledge.documents import slugify
from northwind_knowledge.embeddings import EmbeddingProvider
from northwind_knowledge.retrieval import Method, RetrievalConfig, RetrievedChunk, search
from northwind_observability.metrics import record_degraded

logger = logging.getLogger(__name__)

# Sections given to the model per search. Recall@5 is what M4 measured.
TOP_K = 5
# A query embedding normally takes well under a second; waiting longer than this
# costs the customer more than keyword search loses.
EMBEDDING_TIMEOUT_SECONDS = 5.0


class KnowledgeRetriever:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        embeddings: EmbeddingProvider,
        config: RetrievalConfig | None = None,
        *,
        breaker: CircuitBreaker | None = None,
    ) -> None:
        self._sessions = sessions
        self._embeddings = embeddings
        self._config = config or RetrievalConfig()
        self._breaker = breaker or CircuitBreaker("embeddings")
        self._keyword = KeywordRetriever(sessions, self._config)
        if (embeddings.model, embeddings.dimensions) != (
            self._config.model,
            self._config.dimensions,
        ):
            # Vectors of different models are never comparable (ADR 0003).
            raise ValueError("the embedding provider does not match the retrieval config")

    async def search(self, query: str) -> KnowledgeResult:
        try:
            self._breaker.before_call()
            # Its own span: the embedding call is not an instrumented HTTP client, and
            # the latency breakdown needs it apart from the database search.
            with tracer.start_as_current_span(
                "embeddings",
                kind=SpanKind.CLIENT,
                attributes={
                    "gen_ai.operation.name": "embeddings",
                    "gen_ai.request.model": self._embeddings.model,
                },
            ):
                async with asyncio.timeout(call_timeout(EMBEDDING_TIMEOUT_SECONDS)):
                    embedded = await self._embeddings.embed([query])
        except Exception as exc:
            # Any failure of the embedding call, including an open breaker and a turn
            # with no time left: the database is still there, so keyword search is.
            if isinstance(exc, DeadlineExceededError):
                self._breaker.release_probe()
            elif not isinstance(exc, CircuitOpenError):
                self._breaker.record_failure()
            logger.warning("query embedding failed (%s): keyword search", type(exc).__name__)
            record_degraded("retrieval_keyword")
            return await self._keyword.search(query)
        self._breaker.record_success()
        async with self._sessions() as session:
            chunks = await search(
                session,
                query,
                method=Method.VECTOR,
                k=TOP_K,
                config=self._config,
                query_vector=embedded.vectors[0],
            )
        return _result(chunks, embedded.tokens, "vector")


class KeywordRetriever:
    """Postgres full-text search only: no embeddings, so no API calls and no cost. For
    the API's scripted demo mode; M4 measured it below vector search (ADR 0003)."""

    def __init__(
        self, sessions: async_sessionmaker[AsyncSession], config: RetrievalConfig | None = None
    ) -> None:
        self._sessions = sessions
        self._config = config or RetrievalConfig()

    async def search(self, query: str) -> KnowledgeResult:
        async with self._sessions() as session:
            chunks = await search(
                session, query, method=Method.KEYWORD, k=TOP_K, config=self._config
            )
        return _result(chunks, 0, "keyword")


def _result(chunks: list[RetrievedChunk], embedding_tokens: int, method: str) -> KnowledgeResult:
    return KnowledgeResult(
        hits=[
            KnowledgeHit(
                document_id=chunk.document_id,
                # The chunk's own heading: a whole H2 chunk also lists its
                # subsections' slugs, which it must not be cited as.
                section_slug=slugify(chunk.section),
                title=chunk.title,
                section=chunk.section,
                score=chunk.score,
                text=chunk.text,
            )
            for chunk in chunks
        ],
        embedding_tokens=embedding_tokens,
        method=method,
    )
