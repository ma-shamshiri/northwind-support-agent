"""Incremental, idempotent ingestion of the knowledge base into Postgres.

One run, for one chunking profile and one embedding model:

1. Upsert document rows; delete documents no longer on disk (their chunks go with
   them by cascade).
2. Chunk every document, which is local and free, and replace a document's chunk
   rows for this profile only where they differ from what is stored.
3. Embed only the chunk inputs that have no embedding yet for this model and
   dimensions, in batches, committing after each batch.
4. Delete embeddings that no chunk references any more.

Re-running on an unchanged knowledge base makes no embedding calls at all: every
input hash already has its vector. Editing one section re-embeds only that section's
chunk, because unchanged text keeps its hash. This is what keeps cost bounded, and
it also keeps the index correct: a stale vector can never stay attached to changed
text, because the vector is looked up by the hash of the exact text it was made
from.

Embedding batches commit one at a time, so an interrupted run keeps its progress
and the next run continues where it stopped.

Chunks for other profiles are not touched; ingest each profile you evaluate.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_knowledge.chunking import Chunk, ChunkingProfile, chunk_document
from northwind_knowledge.documents import Document
from northwind_knowledge.embeddings import EmbeddingProvider
from northwind_knowledge.identifiers import identifiers
from northwind_knowledge.models import KbChunk, KbDocument, KbEmbedding

# Far below OpenAI's per-request limits (2,048 inputs, 300,000 tokens).
DEFAULT_BATCH_SIZE = 128


@dataclass
class IngestReport:
    profile: str
    model: str
    dimensions: int
    dry_run: bool
    documents: int = 0
    documents_added: list[str] = field(default_factory=list)
    documents_changed: list[str] = field(default_factory=list)
    documents_deleted: list[str] = field(default_factory=list)
    chunks: int = 0
    # Documents whose chunk rows for this profile were rebuilt.
    documents_rechunked: list[str] = field(default_factory=list)
    inputs_to_embed: int = 0
    characters_to_embed: int = 0
    embedding_calls: int = 0
    inputs_embedded: int = 0
    tokens: int = 0
    embeddings_deleted: int = 0


async def ingest(
    sessions: async_sessionmaker[AsyncSession],
    documents: Sequence[Document],
    profile: ChunkingProfile,
    model: str,
    dimensions: int,
    provider: EmbeddingProvider | None,
    *,
    dry_run: bool = False,
    batch_size: int = DEFAULT_BATCH_SIZE,
) -> IngestReport:
    """Brings the database in line with `documents` for `model` at `dimensions`.

    With `dry_run`, changes nothing, calls nothing and reports what a real run would
    do; no provider is needed then, so a dry run never needs an API key.
    """
    if not dry_run and (
        provider is None or (provider.model, provider.dimensions) != (model, dimensions)
    ):
        raise ValueError("a real run needs a provider for exactly this model and dimensions")
    report = IngestReport(profile.name, model, dimensions, dry_run)
    chunks = {d.id: chunk_document(d, profile) for d in documents}
    report.documents = len(documents)
    report.chunks = sum(len(c) for c in chunks.values())

    async with sessions() as session:
        await _sync_documents(session, documents, chunks, profile, report)
        # A dry run computes the same changes and then discards them.
        if dry_run:
            await session.rollback()
        else:
            await session.commit()

    missing = await _missing_inputs(sessions, chunks, model, dimensions)
    report.inputs_to_embed = len(missing)
    report.characters_to_embed = sum(len(text) for text in missing.values())
    if dry_run or provider is None:
        return report

    pending = list(missing.items())
    for start in range(0, len(pending), batch_size):
        batch = pending[start : start + batch_size]
        result = await provider.embed([text for _, text in batch])
        report.embedding_calls += 1
        report.inputs_embedded += len(batch)
        report.tokens += result.tokens
        async with sessions() as session, session.begin():
            rows = [
                {
                    "model": model,
                    "dimensions": dimensions,
                    "input_hash": input_hash,
                    "embedding": vector,
                }
                for (input_hash, _), vector in zip(batch, result.vectors, strict=True)
            ]
            # A concurrent run may have stored the same vector; it is identical.
            await session.execute(insert(KbEmbedding).values(rows).on_conflict_do_nothing())

    async with sessions() as session, session.begin():
        referenced = select(KbChunk.input_hash)
        deleted = await session.execute(
            delete(KbEmbedding)
            .where(KbEmbedding.input_hash.not_in(referenced))
            .returning(KbEmbedding.input_hash)
        )
        report.embeddings_deleted = len(deleted.all())
    return report


async def _sync_documents(
    session: AsyncSession,
    documents: Sequence[Document],
    chunks: dict[str, list[Chunk]],
    profile: ChunkingProfile,
    report: IngestReport,
) -> None:
    stored = {row.id: row for row in (await session.scalars(select(KbDocument))).all()}
    on_disk = {d.id for d in documents}

    for doc_id in sorted(stored.keys() - on_disk):
        await session.delete(stored[doc_id])
        report.documents_deleted.append(doc_id)

    for document in documents:
        row = stored.get(document.id)
        if row is None:
            session.add(_document_row(document))
            report.documents_added.append(document.id)
        elif row.source_hash != document.source_hash:
            fresh = _document_row(document)
            for column in ("title", "category", "status", "superseded_by", "applies_to"):
                setattr(row, column, getattr(fresh, column))
            row.last_reviewed = fresh.last_reviewed
            row.source_hash = fresh.source_hash
            row.updated_at = func.now()
            report.documents_changed.append(document.id)
    await session.flush()

    existing: dict[str, list[tuple[object, ...]]] = {}
    rows = await session.scalars(
        select(KbChunk).where(KbChunk.profile == profile.name).order_by(KbChunk.ordinal)
    )
    for chunk_row in rows:
        existing.setdefault(chunk_row.document_id, []).append(_stored_key(chunk_row))

    for document in documents:
        wanted = [_chunk_key(c) for c in chunks[document.id]]
        if existing.get(document.id) == wanted:
            continue
        await session.execute(
            delete(KbChunk).where(
                KbChunk.profile == profile.name, KbChunk.document_id == document.id
            )
        )
        session.add_all(_chunk_row(document.id, profile.name, c) for c in chunks[document.id])
        report.documents_rechunked.append(document.id)


async def _missing_inputs(
    sessions: async_sessionmaker[AsyncSession],
    chunks: dict[str, list[Chunk]],
    model: str,
    dimensions: int,
) -> dict[bytes, str]:
    """Inputs without an embedding for this provider, by hash, in document order."""
    wanted: dict[bytes, str] = {}
    for doc_chunks in chunks.values():
        for chunk in doc_chunks:
            wanted.setdefault(chunk.input_hash, chunk.embed_input)
    async with sessions() as session:
        present = set(
            await session.scalars(
                select(KbEmbedding.input_hash).where(
                    KbEmbedding.model == model,
                    KbEmbedding.dimensions == dimensions,
                    KbEmbedding.input_hash.in_(list(wanted)),
                )
            )
        )
    return {h: text for h, text in wanted.items() if h not in present}


def _document_row(document: Document) -> KbDocument:
    return KbDocument(
        id=document.id,
        title=document.title,
        category=document.category,
        status=document.status.value,
        superseded_by=document.superseded_by,
        applies_to=list(document.applies_to),
        last_reviewed=document.last_reviewed,
        source_hash=document.source_hash,
    )


def _chunk_row(document_id: str, profile: str, chunk: Chunk) -> KbChunk:
    return KbChunk(
        document_id=document_id,
        profile=profile,
        ordinal=chunk.ordinal,
        section=chunk.section,
        section_path=chunk.section_path,
        section_slugs=list(chunk.section_slugs),
        text=chunk.text,
        embed_input=chunk.embed_input,
        input_hash=chunk.input_hash,
        identifiers=" ".join(identifiers(f"{chunk.section_path}\n{chunk.text}")),
    )


def _chunk_key(chunk: Chunk) -> tuple[object, ...]:
    return (
        chunk.ordinal,
        chunk.section,
        chunk.section_path,
        list(chunk.section_slugs),
        chunk.text,
        chunk.input_hash,
        " ".join(identifiers(f"{chunk.section_path}\n{chunk.text}")),
    )


def _stored_key(row: KbChunk) -> tuple[object, ...]:
    return (
        row.ordinal,
        row.section,
        row.section_path,
        list(row.section_slugs),
        row.text,
        row.input_hash,
        row.identifiers,
    )
