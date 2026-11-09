import shutil
from pathlib import Path

import pytest
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_knowledge.chunking import DEFAULT_PROFILE, PROFILES, chunk_document
from northwind_knowledge.documents import load_documents
from northwind_knowledge.embeddings import FAKE_MODEL, FakeEmbeddings
from northwind_knowledge.ingest import IngestReport, ingest
from northwind_knowledge.models import KbChunk, KbDocument, KbEmbedding

pytestmark = pytest.mark.integration

KNOWLEDGE_BASE = Path(__file__).resolve().parents[4] / "knowledge_base"
# A small corpus for the edit tests: two related documents and a superseded one.
SAMPLE = ("nw-g5-error-codes", "service-credit-policy", "service-credit-policy-2024")

Sessions = async_sessionmaker[AsyncSession]


def _sample(tmp_path: Path) -> Path:
    directory = tmp_path / "knowledge_base"
    directory.mkdir()
    for doc_id in SAMPLE:
        shutil.copy(KNOWLEDGE_BASE / f"{doc_id}.md", directory)
    return directory


async def _run(sessions: Sessions, directory: Path, provider: FakeEmbeddings) -> IngestReport:
    return await ingest(
        sessions,
        load_documents(directory),
        DEFAULT_PROFILE,
        provider.model,
        provider.dimensions,
        provider,
    )


async def _count(sessions: Sessions, model: type[object]) -> int:
    async with sessions() as session:
        return await session.scalar(select(func.count()).select_from(model)) or 0


async def test_first_run_embeds_everything_and_a_rerun_calls_nothing(sessions: Sessions) -> None:
    documents = load_documents(KNOWLEDGE_BASE)
    distinct = {c.input_hash for d in documents for c in chunk_document(d, DEFAULT_PROFILE)}
    provider = FakeEmbeddings()

    first = await _run(sessions, KNOWLEDGE_BASE, provider)
    assert len(first.documents_added) == len(documents)
    assert first.inputs_embedded == len(distinct) == provider.inputs
    assert first.embedding_calls == provider.calls > 1  # batched
    assert first.tokens > 0
    assert await _count(sessions, KbEmbedding) == len(distinct)
    assert await _count(sessions, KbChunk) == first.chunks

    rerun = FakeEmbeddings()
    second = await _run(sessions, KNOWLEDGE_BASE, rerun)
    assert (rerun.calls, rerun.inputs) == (0, 0)
    assert (second.embedding_calls, second.inputs_embedded, second.tokens) == (0, 0, 0)
    assert second.documents_added == second.documents_changed == second.documents_deleted == []
    assert second.documents_rechunked == []
    assert second.embeddings_deleted == 0


async def test_editing_one_section_re_embeds_only_that_chunk(
    sessions: Sessions, tmp_path: Path
) -> None:
    directory = _sample(tmp_path)
    await _run(sessions, directory, FakeEmbeddings())
    before = await _count(sessions, KbEmbedding)

    path = directory / "nw-g5-error-codes.md"
    path.write_text(path.read_text().replace("cooled down for 20 minutes", "cooled for 30 minutes"))
    provider = FakeEmbeddings()
    report = await _run(sessions, directory, provider)

    assert report.documents_changed == report.documents_rechunked == ["nw-g5-error-codes"]
    assert (provider.calls, provider.inputs) == (1, 1)
    # The old vector of the edited section is no longer referenced and is removed.
    assert report.embeddings_deleted == 1
    assert await _count(sessions, KbEmbedding) == before
    async with sessions() as session:
        texts = await session.scalars(
            select(KbChunk.text).where(KbChunk.section == "E-107: overheating")
        )
        assert ["cooled for 30 minutes" in t for t in texts] == [True]


async def test_deleting_a_document_removes_its_chunks_and_vectors(
    sessions: Sessions, tmp_path: Path
) -> None:
    directory = _sample(tmp_path)
    await _run(sessions, directory, FakeEmbeddings())
    removed = load_documents(directory)[0]
    removed_chunks = len(chunk_document(removed, DEFAULT_PROFILE))
    chunks_before = await _count(sessions, KbChunk)
    (directory / f"{removed.id}.md").unlink()

    provider = FakeEmbeddings()
    report = await _run(sessions, directory, provider)

    assert report.documents_deleted == [removed.id]
    assert provider.calls == 0
    assert report.embeddings_deleted == removed_chunks
    assert await _count(sessions, KbChunk) == chunks_before - removed_chunks
    async with sessions() as session:
        assert await session.get(KbDocument, removed.id) is None


async def test_dry_run_writes_and_calls_nothing(sessions: Sessions, tmp_path: Path) -> None:
    directory = _sample(tmp_path)
    report = await ingest(
        sessions, load_documents(directory), DEFAULT_PROFILE, FAKE_MODEL, 64, None, dry_run=True
    )
    assert report.documents_added == sorted(SAMPLE)
    assert report.inputs_to_embed == report.chunks > 0
    assert report.characters_to_embed > 0
    assert await _count(sessions, KbDocument) == 0
    assert await _count(sessions, KbChunk) == 0


async def test_a_real_run_needs_a_matching_provider(sessions: Sessions, tmp_path: Path) -> None:
    documents = load_documents(_sample(tmp_path))
    with pytest.raises(ValueError, match="needs a provider"):
        await ingest(sessions, documents, DEFAULT_PROFILE, FAKE_MODEL, 64, None)
    with pytest.raises(ValueError, match="needs a provider"):
        await ingest(sessions, documents, DEFAULT_PROFILE, FAKE_MODEL, 32, FakeEmbeddings(64))


async def test_models_and_profiles_live_side_by_side(sessions: Sessions, tmp_path: Path) -> None:
    directory = _sample(tmp_path)
    documents = load_documents(directory)
    chunk_count = sum(len(chunk_document(d, DEFAULT_PROFILE)) for d in documents)
    large, small = FakeEmbeddings(64), FakeEmbeddings(32)

    await _run(sessions, directory, large)
    await _run(sessions, directory, small)
    # The second model embeds everything again, under its own key.
    assert large.inputs == small.inputs == chunk_count

    plain = PROFILES["sections-2000-plain"]
    report = await ingest(sessions, documents, plain, FAKE_MODEL, 64, FakeEmbeddings(64))
    # Without the header, every input differs, so every chunk needs its own vector.
    assert report.inputs_embedded == chunk_count

    async with sessions() as session:
        rows = await session.execute(
            select(KbEmbedding.dimensions, func.count()).group_by(KbEmbedding.dimensions)
        )
        assert dict(rows.all()) == {64: 2 * chunk_count, 32: chunk_count}
        profiles = await session.execute(
            select(KbChunk.profile, func.count()).group_by(KbChunk.profile)
        )
        assert dict(profiles.all()) == {
            DEFAULT_PROFILE.name: chunk_count,
            plain.name: chunk_count,
        }


async def test_superseded_documents_are_ingested_with_their_status(
    sessions: Sessions, tmp_path: Path
) -> None:
    await _run(sessions, _sample(tmp_path), FakeEmbeddings())
    async with sessions() as session:
        old = await session.get(KbDocument, "service-credit-policy-2024")
    assert old is not None
    assert (old.status, old.superseded_by) == ("superseded", "service-credit-policy")


async def test_identifiers_are_stored_in_compact_form(sessions: Sessions, tmp_path: Path) -> None:
    await _run(sessions, _sample(tmp_path), FakeEmbeddings())
    async with sessions() as session:
        stored = await session.scalar(
            select(KbChunk.identifiers).where(KbChunk.section == "E-104: gateway not activated")
        )
        assert stored is not None
        assert "e104" in stored.split()
        # The NW-G5e mention in this section stays distinct from the NW-G5.
        assert {"nwg5", "nwg5e"} <= set(stored.split())


async def test_embedding_length_must_match_its_dimensions(sessions: Sessions) -> None:
    async with sessions() as session:
        session.add(
            KbEmbedding(model="m", dimensions=3, input_hash=b"\x00" * 32, embedding=[1.0, 0.0])
        )
        with pytest.raises(IntegrityError, match="embedding_has_dimensions"):
            await session.commit()


async def test_search_vector_is_generated(sessions: Sessions, tmp_path: Path) -> None:
    await _run(sessions, _sample(tmp_path), FakeEmbeddings())
    async with sessions() as session:
        hits = await session.scalar(
            select(func.count())
            .select_from(KbChunk)
            .where(KbChunk.search_vector.op("@@")(text("to_tsquery('simple', 'e104')")))
        )
    assert hits is not None
    assert hits > 0
