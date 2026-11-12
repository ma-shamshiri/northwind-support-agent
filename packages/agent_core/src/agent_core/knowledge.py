"""Knowledge search for the agent: M4's default retrieval (ADR 0003) behind KnowledgeSearch.

Vector search over the configured embedding model and dimensions, which must match
what ingestion stored (`RetrievalConfig` defaults: text-embedding-3-large at 1536).
Tests pass the fake embedding provider and its config instead.
"""

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core.context import KnowledgeHit, KnowledgeResult
from northwind_knowledge.documents import slugify
from northwind_knowledge.embeddings import EmbeddingProvider
from northwind_knowledge.retrieval import Method, RetrievalConfig, RetrievedChunk, search

# Sections given to the model per search. Recall@5 is what M4 measured.
TOP_K = 5


class KnowledgeRetriever:
    def __init__(
        self,
        sessions: async_sessionmaker[AsyncSession],
        embeddings: EmbeddingProvider,
        config: RetrievalConfig | None = None,
    ) -> None:
        self._sessions = sessions
        self._embeddings = embeddings
        self._config = config or RetrievalConfig()
        if (embeddings.model, embeddings.dimensions) != (
            self._config.model,
            self._config.dimensions,
        ):
            # Vectors of different models are never comparable (ADR 0003).
            raise ValueError("the embedding provider does not match the retrieval config")

    async def search(self, query: str) -> KnowledgeResult:
        embedded = await self._embeddings.embed([query])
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
