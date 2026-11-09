"""Keyword, vector and hybrid retrieval over the knowledge chunks.

One entry point, `search`, used by the evaluation runner now and by the agent later.

- **Keyword:** Postgres full-text search, ranked with `ts_rank_cd`. Customers write
  long, vague questions, and `plainto_tsquery` requires every word to match, which
  would usually find nothing; the query's words are therefore combined with OR, so
  a chunk matching more of them (and matching them in titles and headings) ranks
  higher. Identifiers are taken out of the text first and matched in compact form
  (identifiers.py), so `NW-G5` finds `nwg5` and never the NW-G5e's `nwg5e`.
- **Vector:** cosine distance (`<=>`) between the query embedding and the chunk
  embeddings of one model and dimensions. Exact search, no approximate index.
- **Hybrid:** reciprocal rank fusion of the two ranked lists: each chunk scores
  `sum(1 / (rrf_k + rank))` over the lists it appears in. Fusion uses ranks, not the
  raw scores, because a `ts_rank_cd` value and a cosine similarity are on unrelated
  scales whose spread changes from query to query; ranks are comparable, and a
  chunk near the top of both lists wins.

Superseded documents are excluded unless `include_superseded` is set; the filter is
applied inside each method, before fusion.
"""

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum

from pgvector.sqlalchemy import VECTOR
from sqlalchemy import bindparam, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_knowledge.chunking import DEFAULT_PROFILE
from northwind_knowledge.embeddings import DEFAULT_OPENAI_MODEL, OPENAI_DEFAULT_DIMENSIONS
from northwind_knowledge.identifiers import identifiers, strip_identifiers
from northwind_knowledge.models import KbChunk, KbDocument

MAX_K = 50


class Method(StrEnum):
    KEYWORD = "keyword"
    VECTOR = "vector"
    HYBRID = "hybrid"


@dataclass(frozen=True)
class RetrievalConfig:
    profile: str = DEFAULT_PROFILE.name
    model: str = DEFAULT_OPENAI_MODEL
    dimensions: int = OPENAI_DEFAULT_DIMENSIONS[DEFAULT_OPENAI_MODEL]
    # Reciprocal rank fusion constant: larger values flatten the advantage of the
    # very top ranks. 60 is the value from the original RRF paper.
    rrf_k: int = 60
    # How many results each method contributes to fusion.
    candidates: int = 50


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: uuid.UUID
    document_id: str
    title: str
    section: str
    section_path: str
    section_slugs: tuple[str, ...]
    text: str
    # Method-specific: ts_rank_cd, cosine similarity, or the fused RRF score.
    score: float


_KEYWORD = text(
    """
    WITH q AS (
        SELECT replace(plainto_tsquery('english', :words)::text, '&', '|')::tsquery
               || to_tsquery('simple', :identifiers) AS query
    )
    SELECT c.id, ts_rank_cd(c.search_vector, q.query) AS score
    FROM kb_chunks c
    JOIN kb_documents d ON d.id = c.document_id
    CROSS JOIN q
    WHERE c.profile = :profile
      AND c.search_vector @@ q.query
      AND (:include_superseded OR d.status = 'current')
    ORDER BY score DESC, c.document_id, c.ordinal
    LIMIT :limit
    """
)

_VECTOR = text(
    """
    SELECT c.id, 1 - (e.embedding <=> CAST(:query_vector AS vector)) AS score
    FROM kb_chunks c
    JOIN kb_embeddings e
      ON e.input_hash = c.input_hash AND e.model = :model AND e.dimensions = :dimensions
    JOIN kb_documents d ON d.id = c.document_id
    WHERE c.profile = :profile
      AND (:include_superseded OR d.status = 'current')
    ORDER BY e.embedding <=> CAST(:query_vector AS vector), c.document_id, c.ordinal
    LIMIT :limit
    """
).bindparams(bindparam("query_vector", type_=VECTOR()))


async def search(
    session: AsyncSession,
    query: str,
    *,
    method: Method,
    k: int,
    config: RetrievalConfig,
    query_vector: Sequence[float] | None = None,
    include_superseded: bool = False,
) -> list[RetrievedChunk]:
    """The top `k` chunks for `query`, best first.

    Vector and hybrid search need `query_vector`: the query embedded with
    `config.model` at `config.dimensions` (the caller embeds, so it can batch and
    account for tokens).
    """
    if not 1 <= k <= MAX_K:
        raise ValueError(f"k must be between 1 and {MAX_K}")
    if method is Method.KEYWORD:
        ranked = await keyword_ranking(session, query, k, config, include_superseded)
        return await _details(session, ranked)

    if query_vector is None:
        raise ValueError(f"{method} search needs a query vector")
    if len(query_vector) != config.dimensions:
        raise ValueError("query vector does not match the configured dimensions")
    if method is Method.VECTOR:
        ranked = await vector_ranking(session, query_vector, k, config, include_superseded)
    else:
        lists = [
            await keyword_ranking(session, query, config.candidates, config, include_superseded),
            await vector_ranking(
                session, query_vector, config.candidates, config, include_superseded
            ),
        ]
        ranked = fuse([[chunk_id for chunk_id, _ in ranking] for ranking in lists], config.rrf_k)
        ranked = ranked[:k]
    return await _details(session, ranked)


async def keyword_ranking(
    session: AsyncSession, query: str, limit: int, config: RetrievalConfig, include_superseded: bool
) -> list[tuple[uuid.UUID, float]]:
    found = identifiers(query)
    words = strip_identifiers(query)
    if not found and not words.strip():
        return []
    rows = await session.execute(
        _KEYWORD,
        {
            "words": words,
            # Compact identifiers contain only [a-z0-9], so they are safe tsquery words.
            "identifiers": " | ".join(found),
            "profile": config.profile,
            "include_superseded": include_superseded,
            "limit": limit,
        },
    )
    return [(row.id, float(row.score)) for row in rows]


async def vector_ranking(
    session: AsyncSession,
    query_vector: Sequence[float],
    limit: int,
    config: RetrievalConfig,
    include_superseded: bool,
) -> list[tuple[uuid.UUID, float]]:
    rows = await session.execute(
        _VECTOR,
        {
            "query_vector": list(query_vector),
            "model": config.model,
            "dimensions": config.dimensions,
            "profile": config.profile,
            "include_superseded": include_superseded,
            "limit": limit,
        },
    )
    return [(row.id, float(row.score)) for row in rows]


def fuse(rankings: Sequence[Sequence[uuid.UUID]], rrf_k: int) -> list[tuple[uuid.UUID, float]]:
    """Reciprocal rank fusion: `sum(1 / (rrf_k + rank))`, ranks starting at 1.

    Ties are broken by the best rank the item reached in any list, then by the order
    of the lists, so the result is deterministic.
    """
    scores: dict[uuid.UUID, float] = {}
    best: dict[uuid.UUID, tuple[int, int]] = {}
    for list_index, ranking in enumerate(rankings):
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (rrf_k + rank)
            best[item] = min(best.get(item, (rank, list_index)), (rank, list_index))
    return sorted(scores.items(), key=lambda pair: (-pair[1], best[pair[0]]))


async def _details(
    session: AsyncSession, ranked: Sequence[tuple[uuid.UUID, float]]
) -> list[RetrievedChunk]:
    if not ranked:
        return []
    rows = await session.execute(
        select(KbChunk, KbDocument.title)
        .join(KbDocument, KbDocument.id == KbChunk.document_id)
        .where(KbChunk.id.in_([chunk_id for chunk_id, _ in ranked]))
    )
    by_id: Mapping[uuid.UUID, tuple[KbChunk, str]] = {
        chunk.id: (chunk, title) for chunk, title in rows.all()
    }
    return [
        RetrievedChunk(
            chunk_id=chunk.id,
            document_id=chunk.document_id,
            title=title,
            section=chunk.section,
            section_path=chunk.section_path,
            section_slugs=tuple(chunk.section_slugs),
            text=chunk.text,
            score=score,
        )
        for chunk_id, score in ranked
        for chunk, title in [by_id[chunk_id]]
    ]
