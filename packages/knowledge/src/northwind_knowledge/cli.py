"""Knowledge base command line.

    uv run northwind-knowledge validate
    uv run northwind-knowledge ingest --dry-run
    uv run northwind-knowledge ingest [--profile P] [--model M] [--dimensions N]
    uv run northwind-knowledge ingest --provider fake
    uv run northwind-knowledge search "my internet drops every evening" [-k 5]
    uv run northwind-knowledge eval --split dev --config keyword --config vector --config hybrid
    uv run northwind-knowledge overlap
    uv run northwind-knowledge report results/retrieval/<run>
    uv run northwind-knowledge compare results/retrieval/<run> ... --out <file>.md

`validate` checks every document's front matter and structure, then its consistency
with the backoffice and the agent policy (facts.py). It prints every problem and
exits 1 if there are any. It opens no connection and calls no API.

`ingest` brings the knowledge tables in line with `knowledge_base/` (see ingest.py).
It needs DATABASE_URL. With the default OpenAI provider it needs OPENAI_API_KEY and
makes paid API calls, but only for chunks that have no embedding yet; `--dry-run`
reports how many inputs and characters would be embedded without calling anything.
`--provider fake` uses the offline test embeddings.

`eval` runs configurations (presets in evaluation/runner.py) over one split of the
question set and writes a dated folder under results/retrieval/. It refuses to run
with uncommitted changes (outside results/) unless --allow-dirty, which is recorded.
The held-out split needs --confirm-heldout and a reviewed question set, and runs only
once per question set version.

`report` recomputes a saved run's statistics (bootstrap intervals, paired
comparisons) from its per_question.jsonl and rewrites its summary.md. `compare` writes
the same statistics across several runs on one question set and split. Neither
searches or calls an API.

`overlap` prints how much the questions' wording overlaps with their labelled
sections, per category (evaluation/overlap.py). Local only: no connection, no API.

`search` prints keyword, vector and hybrid results side by side. Vector and hybrid
search embed the query, which is one small paid call with the OpenAI provider; use
`--provider fake` against a database ingested with `--provider fake` to stay offline.

Paths are relative to the current directory; run commands from the repository root.
"""

import argparse
import asyncio
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from pydantic import ValidationError

from northwind_knowledge.chunking import DEFAULT_PROFILE, PROFILES
from northwind_knowledge.config import KnowledgeSettings
from northwind_knowledge.db import create_engine, session_factory
from northwind_knowledge.documents import KnowledgeBaseError, load_documents
from northwind_knowledge.embeddings import (
    DEFAULT_RETRIEVAL_DIMENSIONS,
    DEFAULT_RETRIEVAL_MODEL,
    FAKE_DIMENSIONS,
    FAKE_MODEL,
    OPENAI_DEFAULT_DIMENSIONS,
    EmbeddingProvider,
    FakeEmbeddings,
    OpenAIEmbeddings,
)
from northwind_knowledge.evaluation.dataset import (
    DEFAULT_DATASET,
    DatasetError,
    Split,
    load_dataset,
)
from northwind_knowledge.evaluation.overlap import question_overlaps, summarise_overlap
from northwind_knowledge.evaluation.runner import (
    DEFAULT_RESULTS_DIR,
    PRESETS,
    CoverageError,
    RunContext,
    compare_runs,
    previous_heldout_runs,
    refresh_run,
    run_evaluation,
    with_fake_embeddings,
    write_run,
)
from northwind_knowledge.facts import check_documents
from northwind_knowledge.ingest import IngestReport, ingest
from northwind_knowledge.retrieval import Method, RetrievalConfig, RetrievedChunk, search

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
    # Without --model: the retrieval default (large at 1536). With --model alone: that
    # model at its full size, as in the recorded evaluation runs.
    if args.model is None:
        return DEFAULT_RETRIEVAL_MODEL, args.dimensions or DEFAULT_RETRIEVAL_DIMENSIONS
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


async def _search(args: argparse.Namespace) -> int:
    try:
        settings = KnowledgeSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    provider = _provider(args, settings)
    if provider is None:
        return 2
    model, dimensions = _space(args)
    config = RetrievalConfig(profile=args.profile, model=model, dimensions=dimensions)
    engine = create_engine(settings.database_url.get_secret_value())
    try:
        embedded = await provider.embed([args.query])
        async with session_factory(engine)() as session:
            results = {
                method: await search(
                    session,
                    args.query,
                    method=method,
                    k=args.k,
                    config=config,
                    query_vector=embedded.vectors[0],
                    include_superseded=args.include_superseded,
                )
                for method in Method
            }
    finally:
        await engine.dispose()
        if isinstance(provider, OpenAIEmbeddings):
            await provider.close()
    sys.stdout.write(
        f"Query: {args.query}\n"
        f"Profile {config.profile}; model {model}, {dimensions} dimensions;"
        f" query embedding tokens: {embedded.tokens}\n\n"
    )
    sys.stdout.write(_side_by_side(results, args.k))
    return 0


def _git(*args: str) -> str:
    git = shutil.which("git")
    if git is None:
        raise RuntimeError("git is needed to record the commit of an evaluation run")
    # Fixed arguments, no shell: nothing from the user reaches the command line.
    return subprocess.run(  # noqa: S603
        [git, *args], check=True, capture_output=True, text=True
    ).stdout.strip()


async def _eval(args: argparse.Namespace, argv: list[str]) -> int:
    try:
        settings = KnowledgeSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    try:
        documents = load_documents(args.knowledge_base)
        dataset = load_dataset(args.dataset, documents)
    except (KnowledgeBaseError, DatasetError) as exc:
        sys.stderr.write("".join(f"{problem}\n" for problem in exc.problems))
        return 1

    split = Split(args.split)
    commit = _git("rev-parse", "HEAD")
    # Results are written under results/, so earlier result folders do not count.
    dirty = bool(_git("status", "--porcelain", "--", ".", ":(exclude)results"))
    if dirty and not args.allow_dirty:
        sys.stderr.write(
            "Uncommitted changes: commit first so the run names the exact code, or pass"
            " --allow-dirty (recorded in the results).\n"
        )
        return 2
    if split is Split.HELDOUT:
        if not args.confirm_heldout:
            sys.stderr.write(
                "The held-out split is run once, for the final comparison;"
                " pass --confirm-heldout.\n"
            )
            return 2
        if not dataset.reviewed:
            sys.stderr.write("The question set is not marked reviewed; review it first.\n")
            return 2
        if earlier := previous_heldout_runs(args.results_dir, dataset):
            sys.stderr.write(
                f"Version {dataset.version} of the question set already has a held-out run:"
                f" {', '.join(str(p) for p in earlier)}\n"
            )
            return 2
    if not dataset.reviewed:
        sys.stderr.write("Note: the question set is not yet marked reviewed.\n")

    configs = [PRESETS[name] for name in args.config]
    if args.provider == "fake":
        configs = [with_fake_embeddings(c) for c in configs]
    elif settings.openai_api_key is None and any(c.method.value != "keyword" for c in configs):
        sys.stderr.write("OPENAI_API_KEY is not set; it is needed for --provider openai.\n")
        return 2

    opened: list[OpenAIEmbeddings] = []

    def providers(model: str, dimensions: int) -> EmbeddingProvider:
        if args.provider == "fake":
            return FakeEmbeddings(dimensions=dimensions, model=model)
        if settings.openai_api_key is None:
            raise RuntimeError("OPENAI_API_KEY is not set")
        provider = OpenAIEmbeddings(settings.openai_api_key.get_secret_value(), model, dimensions)
        opened.append(provider)
        return provider

    engine = create_engine(settings.database_url.get_secret_value())
    try:
        run = await run_evaluation(session_factory(engine), dataset, split, configs, providers)
    except CoverageError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    finally:
        await engine.dispose()
        for provider in opened:
            await provider.close()

    context = RunContext(
        command="uv run northwind-knowledge " + " ".join(argv),
        commit=commit,
        dirty=dirty,
        created_at=datetime.now(UTC),
    )
    folder = write_run(args.results_dir, run, dataset, documents, context)
    summary = (folder / "summary.md").read_text()
    overall = summary.split("## Overall\n\n", 1)[1].split("\n\n", 1)[0]
    sys.stdout.write(f"{overall}\n\nWrote {folder}\n")
    return 0


def _report(args: argparse.Namespace, argv: list[str]) -> int:
    command = "uv run northwind-knowledge " + " ".join(argv)
    if args.command == "report":
        for folder in args.runs:
            refresh_run(folder, command)
            sys.stdout.write(f"Recomputed {folder / 'summary.md'}\n")
        return 0
    try:
        text = compare_runs(args.runs, command)
    except ValueError as exc:
        sys.stderr.write(f"{exc}\n")
        return 2
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(text)
    sys.stdout.write(f"Wrote {args.out}\n")
    return 0


def _overlap(args: argparse.Namespace) -> int:
    try:
        documents = load_documents(args.knowledge_base)
        dataset = load_dataset(args.dataset, documents)
    except (KnowledgeBaseError, DatasetError) as exc:
        sys.stderr.write("".join(f"{problem}\n" for problem in exc.problems))
        return 1
    summary = summarise_overlap(question_overlaps(dataset, documents))
    lines = [
        f"Question set {args.dataset} version {dataset.version} (sha256 {dataset.sha256[:12]})",
        "| Category | Questions | Mean overlap | Above 60% |",
        "|---|---|---|---|",
    ]
    lines += [
        f"| {name} | {s.questions} | {s.mean:.0%} | {s.above_60} |" for name, s in summary.items()
    ]
    sys.stdout.write("\n".join(lines) + "\n")
    return 0


_COLUMN = 40


def _side_by_side(results: dict[Method, list[RetrievedChunk]], k: int) -> str:
    def cell(text: str) -> str:
        return text if len(text) <= _COLUMN else text[: _COLUMN - 3] + "..."

    lines = ["    " + " | ".join(cell(m.value).ljust(_COLUMN) for m in Method).rstrip()]
    lines.append("    " + "-+-".join("-" * _COLUMN for _ in Method))
    for rank in range(k):
        rows: list[list[str]] = [[], [], []]
        for method in Method:
            hits = results[method]
            hit = hits[rank] if rank < len(hits) else None
            rows[0].append(cell(hit.document_id if hit else ""))
            rows[1].append(cell(f"  {hit.section}" if hit else ""))
            rows[2].append(cell(f"  score {hit.score:.4f}" if hit else ""))
        for index, row in enumerate(rows):
            prefix = f"{rank + 1:>2}. " if index == 0 else "    "
            lines.append(prefix + " | ".join(value.ljust(_COLUMN) for value in row).rstrip())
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
        "--model",
        choices=sorted(OPENAI_DEFAULT_DIMENSIONS),
        help="default: the retrieval default, text-embedding-3-large at 1536 dimensions",
    )
    ingest_cmd.add_argument(
        "--dimensions", type=int, help="default: the model's full size, or 1536 without --model"
    )
    ingest_cmd.add_argument(
        "--dry-run", action="store_true", help="report what would be embedded; call nothing"
    )
    search_cmd = commands.add_parser("search", help="compare keyword, vector and hybrid search")
    search_cmd.add_argument("query")
    search_cmd.add_argument("-k", type=int, default=5, help="results per method (default 5)")
    search_cmd.add_argument("--profile", choices=sorted(PROFILES), default=DEFAULT_PROFILE.name)
    search_cmd.add_argument("--provider", choices=["openai", "fake"], default="openai")
    search_cmd.add_argument(
        "--model",
        choices=sorted(OPENAI_DEFAULT_DIMENSIONS),
        help="default: the retrieval default, text-embedding-3-large at 1536 dimensions",
    )
    search_cmd.add_argument(
        "--dimensions", type=int, help="default: the model's full size, or 1536 without --model"
    )
    search_cmd.add_argument(
        "--include-superseded", action="store_true", help="also search superseded documents"
    )
    eval_cmd = commands.add_parser("eval", help="evaluate retrieval configurations")
    eval_cmd.add_argument("--split", choices=[s.value for s in Split], required=True)
    eval_cmd.add_argument(
        "--config",
        action="append",
        choices=sorted(PRESETS),
        required=True,
        help="repeat to compare several configurations in one run",
    )
    eval_cmd.add_argument("--provider", choices=["openai", "fake"], default="openai")
    eval_cmd.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    eval_cmd.add_argument("--knowledge-base", type=Path, default=DEFAULT_KNOWLEDGE_BASE)
    eval_cmd.add_argument("--results-dir", type=Path, default=DEFAULT_RESULTS_DIR)
    eval_cmd.add_argument("--allow-dirty", action="store_true")
    eval_cmd.add_argument("--confirm-heldout", action="store_true")
    overlap_cmd = commands.add_parser(
        "overlap", help="word overlap between questions and their labelled sections"
    )
    overlap_cmd.add_argument("--dataset", type=Path, default=DEFAULT_DATASET)
    overlap_cmd.add_argument("--knowledge-base", type=Path, default=DEFAULT_KNOWLEDGE_BASE)
    report_cmd = commands.add_parser(
        "report", help="recompute a saved run's statistics and summary (no API calls)"
    )
    report_cmd.add_argument("runs", type=Path, nargs="+")
    compare_cmd = commands.add_parser(
        "compare", help="compare configurations across saved runs (no API calls)"
    )
    compare_cmd.add_argument("runs", type=Path, nargs="+")
    compare_cmd.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)

    if args.command == "validate":
        return _validate(args.knowledge_base)
    if args.command == "ingest":
        return asyncio.run(_ingest(args))
    if args.command == "search":
        return asyncio.run(_search(args))
    if args.command in ("report", "compare"):
        return _report(args, sys.argv[1:] if argv is None else argv)
    if args.command == "overlap":
        return _overlap(args)
    if args.command == "eval":
        return asyncio.run(_eval(args, sys.argv[1:] if argv is None else argv))
    raise AssertionError(f"unhandled command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
