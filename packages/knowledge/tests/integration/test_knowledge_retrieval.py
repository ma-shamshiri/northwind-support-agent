import uuid
from pathlib import Path

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_knowledge.chunking import DEFAULT_PROFILE
from northwind_knowledge.documents import load_documents
from northwind_knowledge.embeddings import FAKE_MODEL, FakeEmbeddings
from northwind_knowledge.ingest import ingest
from northwind_knowledge.models import KbChunk
from northwind_knowledge.retrieval import (
    Method,
    RetrievalConfig,
    fuse,
    keyword_ranking,
    search,
    vector_ranking,
)

pytestmark = pytest.mark.integration

KNOWLEDGE_BASE = Path(__file__).resolve().parents[4] / "knowledge_base"
CONFIG = RetrievalConfig(model=FAKE_MODEL, dimensions=64)

Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture
async def ingested(sessions: Sessions) -> FakeEmbeddings:
    provider = FakeEmbeddings(64)
    await ingest(
        sessions, load_documents(KNOWLEDGE_BASE), DEFAULT_PROFILE, FAKE_MODEL, 64, provider
    )
    return provider


async def _vector(provider: FakeEmbeddings, query: str) -> list[float]:
    return (await provider.embed([query])).vectors[0]


async def _identifiers(session: AsyncSession, chunk_ids: list[uuid.UUID]) -> list[set[str]]:
    rows = await session.execute(
        select(KbChunk.id, KbChunk.identifiers).where(KbChunk.id.in_(chunk_ids))
    )
    by_id = {row.id: set(row.identifiers.split()) for row in rows}
    return [by_id[chunk_id] for chunk_id in chunk_ids]


@pytest.mark.usefixtures("ingested")
async def test_similar_model_numbers_never_match_each_other(sessions: Sessions) -> None:
    async with sessions() as session:
        g5 = await search(session, "NW-G5", method=Method.KEYWORD, k=50, config=CONFIG)
        g5e = await search(session, "NW-G5e", method=Method.KEYWORD, k=50, config=CONFIG)
        assert g5
        assert g5e
        # Every NW-G5 hit carries the NW-G5 identifier, every NW-G5e hit the NW-G5e one:
        # the query for one model does not match the other model's identifier.
        assert all("nwg5" in ids for ids in await _identifiers(session, [c.chunk_id for c in g5]))
        assert all("nwg5e" in ids for ids in await _identifiers(session, [c.chunk_id for c in g5e]))
        g5e_only = {c.chunk_id for c in g5e} - {c.chunk_id for c in g5}
        assert g5e_only, "chunks that mention only the NW-G5e must not match NW-G5"
        # Case and spelling of the customer's query do not matter.
        for spelling in ("nw-g5e", "NW-G5E"):
            same = await search(session, spelling, method=Method.KEYWORD, k=50, config=CONFIG)
            assert [c.chunk_id for c in same] == [c.chunk_id for c in g5e]


@pytest.mark.usefixtures("ingested")
async def test_error_code_spellings_find_the_same_chunks(sessions: Sessions) -> None:
    async with sessions() as session:
        results = [
            [
                c.chunk_id
                for c in await search(session, q, method=Method.KEYWORD, k=10, config=CONFIG)
            ]
            for q in ("E-104", "e-104", "E104")
        ]
        assert results[0]
        assert results[0] == results[1] == results[2]
        found = await search(session, "E104", method=Method.KEYWORD, k=10, config=CONFIG)
        # Both models' E-104 sections, which mean different things, are found.
        sections = {(c.document_id, c.section) for c in found}
        assert ("nw-g5-error-codes", "E-104: gateway not activated") in sections
        assert ("nw-g5e-error-codes", "E-104: login rejected") in sections


@pytest.mark.usefixtures("ingested")
async def test_keyword_search_handles_long_questions_and_stop_words(sessions: Sessions) -> None:
    async with sessions() as session:
        long = await search(
            session,
            "hi my internet keeps cutting out every single evening around 8, what do I do",
            method=Method.KEYWORD,
            k=5,
            config=CONFIG,
        )
        assert len(long) == 5
        assert [c.score for c in long] == sorted((c.score for c in long), reverse=True)
        assert await search(session, "the and of", method=Method.KEYWORD, k=5, config=CONFIG) == []


@pytest.mark.usefixtures("ingested")
@pytest.mark.parametrize("method", list(Method))
async def test_superseded_documents_are_excluded_by_default(
    sessions: Sessions, ingested: FakeEmbeddings, method: Method
) -> None:
    query = "agents could issue credits up to $25 without approval, no 30-day limit"
    vector = await _vector(ingested, query)
    async with sessions() as session:
        default = await search(
            session, query, method=method, k=50, config=CONFIG, query_vector=vector
        )
        included = await search(
            session,
            query,
            method=method,
            k=50,
            config=CONFIG,
            query_vector=vector,
            include_superseded=True,
        )
    assert "service-credit-policy-2024" not in {c.document_id for c in default}
    assert "service-credit-policy-2024" in {c.document_id for c in included}


async def test_vector_search_finds_the_exact_chunk_first(
    sessions: Sessions, ingested: FakeEmbeddings
) -> None:
    async with sessions() as session:
        target = await session.scalar(
            select(KbChunk).where(KbChunk.section == "E-104: gateway not activated").limit(1)
        )
        assert target is not None
        vector = await _vector(ingested, target.embed_input)
        results = await search(
            session, "", method=Method.VECTOR, k=5, config=CONFIG, query_vector=vector
        )
    assert results[0].chunk_id == target.id
    assert results[0].score == pytest.approx(1.0)
    assert results[0].title == "NW-G5 error codes"
    assert results[0].section_path.startswith("NW-G5 error codes > ")
    assert [c.score for c in results] == sorted((c.score for c in results), reverse=True)


async def test_hybrid_is_the_rank_fusion_of_both_lists(
    sessions: Sessions, ingested: FakeEmbeddings
) -> None:
    query = "gateway light is red after a power cut"
    vector = await _vector(ingested, query)
    async with sessions() as session:
        keyword = await keyword_ranking(session, query, CONFIG.candidates, CONFIG, False)
        semantic = await vector_ranking(session, vector, CONFIG.candidates, CONFIG, False)
        hybrid = await search(
            session, query, method=Method.HYBRID, k=10, config=CONFIG, query_vector=vector
        )
    expected = fuse([[i for i, _ in keyword], [i for i, _ in semantic]], CONFIG.rrf_k)[:10]
    assert [(c.chunk_id, c.score) for c in hybrid] == expected


async def test_models_and_dimensions_never_mix(
    sessions: Sessions, ingested: FakeEmbeddings
) -> None:
    small = FakeEmbeddings(32)
    await ingest(sessions, load_documents(KNOWLEDGE_BASE), DEFAULT_PROFILE, FAKE_MODEL, 32, small)
    config = RetrievalConfig(model=FAKE_MODEL, dimensions=32)
    async with sessions() as session:
        # Comparing a 32-dimension query with 64-dimension rows would make pgvector
        # raise; the filter on (model, dimensions) means it never happens.
        results = await search(
            session,
            "",
            method=Method.VECTOR,
            k=50,
            config=config,
            query_vector=await _vector(small, "billing"),
        )
        assert len(results) == 50
        with pytest.raises(ValueError, match="does not match the configured dimensions"):
            await search(
                session,
                "billing",
                method=Method.VECTOR,
                k=5,
                config=config,
                query_vector=await _vector(ingested, "billing"),
            )


@pytest.mark.usefixtures("ingested")
async def test_invalid_requests(sessions: Sessions) -> None:
    async with sessions() as session:
        with pytest.raises(ValueError, match="needs a query vector"):
            await search(session, "q", method=Method.HYBRID, k=5, config=CONFIG)
        with pytest.raises(ValueError, match="k must be between"):
            await search(session, "q", method=Method.KEYWORD, k=0, config=CONFIG)
        other_profile = RetrievalConfig(
            profile="sections-2000-plain", model=FAKE_MODEL, dimensions=64
        )
        assert (
            await search(session, "reset", method=Method.KEYWORD, k=5, config=other_profile) == []
        )
