"""Knowledge base command line.

    uv run northwind-knowledge validate
    uv run northwind-knowledge ingest --dry-run
    uv run northwind-knowledge ingest [--profile P] [--model M] [--dimensions N]
    uv run northwind-knowledge ingest --provider fake

`validate` checks every document's front matter and structure, then its consistency
with the backoffice and the agent policy (facts.py). It prints every problem and
exits 1 if there are any. It opens no connection and calls no API.

`ingest` brings the knowledge tables in line with `knowledge_base/` (see ingest.py).
It needs DATABASE_URL. With the default OpenAI provider it needs OPENAI_API_KEY and
makes paid API calls, but only for chunks that have no embedding yet; `--dry-run`
reports how many inputs and characters would be embedded without calling anything.
`--provider fake` uses the offline test embeddings.

Paths are relative to the current directory; run commands from the repository root.
"""

import argparse
import asyncio
import sys
from pathlib import Path

from pydantic import ValidationError

from northwind_knowledge.chunking import DEFAULT_PROFILE, PROFILES
from northwind_knowledge.config import KnowledgeSettings
from northwind_knowledge.db import create_engine, session_factory
from northwind_knowledge.documents import KnowledgeBaseError, load_documents
from northwind_knowledge.embeddings import (
    DEFAULT_OPENAI_MODEL,
    FAKE_DIMENSIONS,
    FAKE_MODEL,
    OPENAI_DEFAULT_DIMENSIONS,
    EmbeddingProvider,
    FakeEmbeddings,
    OpenAIEmbeddings,
)
from northwind_knowledge.facts import check_documents
from northwind_knowledge.ingest import IngestReport, ingest

DEFAULT_KNOWLEDGE_BASE = Path("knowledge_base")


def _validate(directory: Path) -> int:
    try:
        documents = load_documents(directory)
    except KnowledgeBaseError as exc:
        problems = exc.problems
    else:
        # Imported here: it pulls in the backoffice, which only this command needs.
        from northwind_knowledge.system_facts import load_system_facts

        problems = check_documents(documents, load_system_facts())
    if problems:
        sys.stderr.write("".join(f"{problem}\n" for problem in problems))
        sys.stderr.write(f"{len(problems)} problem(s).\n")
        return 1
    sys.stdout.write(f"{len(documents)} documents valid and consistent with the backoffice.\n")
    return 0


def _space(args: argparse.Namespace) -> tuple[str, int]:
    """The embedding model and dimensions a command works with."""
    if args.provider == "fake":
        return FAKE_MODEL, args.dimensions or FAKE_DIMENSIONS
    return args.model, args.dimensions or OPENAI_DEFAULT_DIMENSIONS[args.model]


def _provider(args: argparse.Namespace, settings: KnowledgeSettings) -> EmbeddingProvider | None:
    model, dimensions = _space(args)
    if args.provider == "fake":
        return FakeEmbeddings(dimensions=dimensions)
    if settings.openai_api_key is None:
        sys.stderr.write("OPENAI_API_KEY is not set; it is needed for --provider openai.\n")
        return None
    return OpenAIEmbeddings(settings.openai_api_key.get_secret_value(), model, dimensions)


async def _ingest(args: argparse.Namespace) -> int:
    try:
        settings = KnowledgeSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    try:
        documents = load_documents(args.knowledge_base)
    except KnowledgeBaseError as exc:
        sys.stderr.write("".join(f"{problem}\n" for problem in exc.problems))
        return 1
    model, dimensions = _space(args)
    # A dry run builds no provider, so it never needs (or touches) an API key.
    provider = None if args.dry_run else _provider(args, settings)
    if provider is None and not args.dry_run:
        return 2
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        report = await ingest(
            session_factory(engine),
            documents,
            PROFILES[args.profile],
            model,
            dimensions,
            provider,
            dry_run=args.dry_run,
        )
    finally:
        await engine.dispose()
        if isinstance(provider, OpenAIEmbeddings):
            await provider.close()
    sys.stdout.write(_format_report(report))
    return 0


def _format_report(report: IngestReport) -> str:
    mode = "Dry run (nothing written, nothing called)" if report.dry_run else "Ingestion"
    lines = [
        f"{mode}: profile {report.profile}, model {report.model}, {report.dimensions} dimensions",
        f"  documents: {report.documents} on disk; added {len(report.documents_added)},"
        f" changed {len(report.documents_changed)}, deleted {len(report.documents_deleted)}",
        f"  chunks: {report.chunks}; documents re-chunked: {len(report.documents_rechunked)}",
        f"  inputs without an embedding: {report.inputs_to_embed}"
        f" ({report.characters_to_embed} characters)",
    ]
    if not report.dry_run:
        lines += [
            f"  embedding calls: {report.embedding_calls}; inputs embedded:"
            f" {report.inputs_embedded}; tokens reported: {report.tokens}",
            f"  unreferenced embeddings deleted: {report.embeddings_deleted}",
        ]
    for label, ids in (
        ("added", report.documents_added),
        ("changed", report.documents_changed),
        ("deleted", report.documents_deleted),
    ):
        if ids and len(ids) <= 10:
            lines.append(f"  {label}: {', '.join(ids)}")
    return "\n".join(lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="northwind-knowledge", description="Knowledge base commands."
    )
    commands = parser.add_subparsers(dest="command", required=True)
    validate = commands.add_parser(
        "validate", help="check documents and their consistency with the backoffice"
    )
    validate.add_argument("--knowledge-base", type=Path, default=DEFAULT_KNOWLEDGE_BASE)
    ingest_cmd = commands.add_parser("ingest", help="chunk, embed and store the knowledge base")
    ingest_cmd.add_argument("--knowledge-base", type=Path, default=DEFAULT_KNOWLEDGE_BASE)
    ingest_cmd.add_argument("--profile", choices=sorted(PROFILES), default=DEFAULT_PROFILE.name)
    ingest_cmd.add_argument("--provider", choices=["openai", "fake"], default="openai")
    ingest_cmd.add_argument(
        "--model", choices=sorted(OPENAI_DEFAULT_DIMENSIONS), default=DEFAULT_OPENAI_MODEL
    )
    ingest_cmd.add_argument("--dimensions", type=int, help="default: the model's full size")
    ingest_cmd.add_argument(
        "--dry-run", action="store_true", help="report what would be embedded; call nothing"
    )
    args = parser.parse_args(argv)

    if args.command == "validate":
        return _validate(args.knowledge_base)
    if args.command == "ingest":
        return asyncio.run(_ingest(args))
    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
