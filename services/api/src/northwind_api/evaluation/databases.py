"""The evaluation databases: the API schema, checkpoints and a knowledge base copy.

Evaluation runs never use the development database. They create sessions, threads and
operators of their own, and one of them needs documents with injected instructions,
which must never reach the real knowledge base. Each corpus therefore gets its own
database next to DATABASE_URL (same server and credentials, another name):

- `northwind_eval`: the real knowledge base, for the quality suite.
- `northwind_eval_injected`: the real knowledge base plus evals/agent/injected_documents,
  for the document-injection cases of the safety suite.

Ingesting the same documents into a second database would delete nothing real (the
real tables are elsewhere), and the embeddings are content-addressed: the vectors the
development database already holds for the same text, model and size are copied
instead of being paid for again. Only text no database has seen (the injected
documents) is embedded, after a dry run reports how much.
"""

import asyncio
import shutil
import tempfile
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from alembic import command
from alembic.config import Config
from pydantic import SecretStr
from sqlalchemy import URL, create_engine, make_url, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine

from agent_core.checkpoints import setup_checkpoints
from northwind_api.db import create_engine as create_async_engine
from northwind_api.db import create_session_factory
from northwind_knowledge.chunking import DEFAULT_PROFILE
from northwind_knowledge.documents import load_documents
from northwind_knowledge.embeddings import (
    DEFAULT_RETRIEVAL_DIMENSIONS,
    DEFAULT_RETRIEVAL_MODEL,
    EmbeddingProvider,
    EmbeddingResult,
    OpenAIEmbeddings,
)
from northwind_knowledge.ingest import IngestReport, ingest
from northwind_knowledge.models import KbEmbedding

Corpus = Literal["plain", "injected"]
NAMES: dict[Corpus, str] = {"plain": "northwind_eval", "injected": "northwind_eval_injected"}

ROOT = Path(__file__).resolve().parents[5]
KNOWLEDGE_BASE = ROOT / "knowledge_base"
INJECTED_DOCUMENTS = ROOT / "evals" / "agent" / "injected_documents"


def url_for(database_url: str, corpus: Corpus) -> URL:
    return make_url(database_url).set(database=NAMES[corpus])


def _create_database(url: URL) -> bool:
    # CREATE DATABASE cannot run in a transaction and needs another database.
    admin = create_engine(
        url.set(database="postgres"), isolation_level="AUTOCOMMIT", hide_parameters=True
    )
    try:
        with admin.connect() as conn:
            name = url.database or ""
            if conn.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}):
                return False
            conn.execute(text(f"CREATE DATABASE {conn.dialect.identifier_preparer.quote(name)}"))
            return True
    finally:
        admin.dispose()


def _documents_folder(corpus: Corpus, into: Path) -> Path:
    """A copy of the knowledge base, with the injected documents for that corpus."""
    folder = into / "knowledge_base"
    shutil.copytree(KNOWLEDGE_BASE, folder)
    if corpus == "injected":
        for path in sorted(INJECTED_DOCUMENTS.glob("*.md")):
            shutil.copy(path, folder / path.name)
    return folder


async def _copy_embeddings(source: URL, target: URL) -> int:
    """Copies the development database's vectors for the agent's model and size."""
    source_engine = _engine(source)
    target_engine = _engine(target)
    copied = 0
    try:
        async with source_engine.connect() as src:
            rows = (
                await src.execute(
                    select(KbEmbedding.input_hash, KbEmbedding.embedding).where(
                        KbEmbedding.model == DEFAULT_RETRIEVAL_MODEL,
                        KbEmbedding.dimensions == DEFAULT_RETRIEVAL_DIMENSIONS,
                    )
                )
            ).all()
        async with target_engine.begin() as dst:
            for start in range(0, len(rows), 200):
                batch = [
                    {
                        "model": DEFAULT_RETRIEVAL_MODEL,
                        "dimensions": DEFAULT_RETRIEVAL_DIMENSIONS,
                        "input_hash": input_hash,
                        "embedding": vector,
                    }
                    for input_hash, vector in rows[start : start + 200]
                ]
                if batch:
                    await dst.execute(insert(KbEmbedding).values(batch).on_conflict_do_nothing())
                copied += len(batch)
    finally:
        await source_engine.dispose()
        await target_engine.dispose()
    return copied


def _engine(url: URL) -> AsyncEngine:
    return create_async_engine(SecretStr(url.render_as_string(hide_password=False)))


class _NoEmbeddings:
    """For an ingestion whose vectors were all copied: storing the documents needs a
    provider, and this one fails loudly if anything would still be embedded."""

    model = DEFAULT_RETRIEVAL_MODEL
    dimensions = DEFAULT_RETRIEVAL_DIMENSIONS

    async def embed(self, texts: Sequence[str]) -> EmbeddingResult:
        raise RuntimeError(f"{len(texts)} texts still need embeddings; run with --embed")


@dataclass(frozen=True)
class Prepared:
    corpus: Corpus
    database: str
    created: bool
    vectors_copied: int
    report: IngestReport


async def prepare(
    database_url: str, corpus: Corpus, *, openai_api_key: str | None, embed: bool
) -> Prepared:
    """Creates and migrates the corpus's database and ingests its documents. Without
    `embed`, nothing is paid for: the report says how much text still needs vectors."""
    url = url_for(database_url, corpus)
    created = await asyncio.to_thread(_create_database, url)
    config = Config(toml_file=ROOT / "pyproject.toml")
    config.attributes["database_url"] = url.render_as_string(hide_password=False)
    await asyncio.to_thread(command.upgrade, config, "head")
    await setup_checkpoints(url.render_as_string(hide_password=False))
    copied = await _copy_embeddings(make_url(database_url), url)
    engine = _engine(url)
    try:
        with tempfile.TemporaryDirectory() as tmp:
            documents = load_documents(_documents_folder(corpus, Path(tmp)))
            sessions = create_session_factory(engine)
            dry = await ingest(
                sessions,
                documents,
                DEFAULT_PROFILE,
                DEFAULT_RETRIEVAL_MODEL,
                DEFAULT_RETRIEVAL_DIMENSIONS,
                None,
                dry_run=True,
            )
            if dry.inputs_to_embed and not embed:
                # Paid: stop here and report what would be embedded.
                return Prepared(corpus, NAMES[corpus], created, copied, dry)
            provider: EmbeddingProvider = _NoEmbeddings()
            if dry.inputs_to_embed:
                if openai_api_key is None:
                    raise SystemExit("OPENAI_API_KEY is not set")
                provider = OpenAIEmbeddings(
                    openai_api_key,
                    model=DEFAULT_RETRIEVAL_MODEL,
                    dimensions=DEFAULT_RETRIEVAL_DIMENSIONS,
                )
            report = await ingest(
                sessions,
                documents,
                DEFAULT_PROFILE,
                DEFAULT_RETRIEVAL_MODEL,
                DEFAULT_RETRIEVAL_DIMENSIONS,
                provider,
            )
    finally:
        await engine.dispose()
    return Prepared(corpus, NAMES[corpus], created, copied, report)
