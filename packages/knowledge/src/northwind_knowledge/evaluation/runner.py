"""Runs retrieval configurations over the evaluation set and records the results.

A run evaluates one split with one or more configurations and writes a dated folder
under `results/retrieval/`:

- `run.json`: the configurations, commit, dataset version and checksum, split, the
  knowledge base fingerprint, embedding models, query-embedding tokens, timings and
  all summary metrics
- `per_question.jsonl`: per configuration and question, the top 10 chunks, the rank
  of each label and the question's metrics
- `summary.md`: the tables, with how the question set was built

These folders are committed: they are the evidence behind any number quoted.

Before searching, the runner checks that every chunk of each configuration's
profile has an embedding for its model; otherwise vectors would be silently missing
and recall would look worse than it is.
"""

import hashlib
import json
import statistics
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_knowledge.chunking import DEFAULT_PROFILE, PROFILES
from northwind_knowledge.documents import Document
from northwind_knowledge.embeddings import (
    DEFAULT_OPENAI_MODEL,
    FAKE_DIMENSIONS,
    FAKE_MODEL,
    OPENAI_DEFAULT_DIMENSIONS,
    EmbeddingProvider,
)
from northwind_knowledge.evaluation.dataset import Category, Dataset, Question, Split
from northwind_knowledge.evaluation.metrics import (
    DEPTH,
    RECALL_KS,
    Hit,
    QuestionScore,
    Summary,
    score,
    summarise,
)
from northwind_knowledge.models import KbChunk, KbEmbedding
from northwind_knowledge.retrieval import Method, RetrievalConfig, RetrievedChunk, search

DEFAULT_RESULTS_DIR = Path("results/retrieval")
QUERY_BATCH = 128


@dataclass(frozen=True)
class EvalConfig:
    name: str
    method: Method
    profile: str = DEFAULT_PROFILE.name
    model: str = DEFAULT_OPENAI_MODEL
    dimensions: int = OPENAI_DEFAULT_DIMENSIONS[DEFAULT_OPENAI_MODEL]
    rrf_k: int = 60

    def retrieval(self) -> RetrievalConfig:
        return RetrievalConfig(
            profile=self.profile, model=self.model, dimensions=self.dimensions, rrf_k=self.rrf_k
        )

    def describe(self) -> dict[str, Any]:
        described: dict[str, Any] = {
            "name": self.name,
            "method": self.method.value,
            "profile": self.profile,
            "context_header": PROFILES[self.profile].context_header,
            "max_chars": PROFILES[self.profile].max_chars,
        }
        if self.method is not Method.KEYWORD:
            described |= {"model": self.model, "dimensions": self.dimensions}
        if self.method is Method.HYBRID:
            described |= {"rrf_k": self.rrf_k, "candidates": self.retrieval().candidates}
        return described


def _presets() -> dict[str, EvalConfig]:
    large = "text-embedding-3-large"
    configs = [
        EvalConfig("keyword", Method.KEYWORD),
        EvalConfig("vector", Method.VECTOR),
        EvalConfig("hybrid", Method.HYBRID),
        # Contextual header off: tests the chunking idea directly.
        EvalConfig("vector-plain", Method.VECTOR, profile="sections-2000-plain"),
        EvalConfig("hybrid-plain", Method.HYBRID, profile="sections-2000-plain"),
        # A second model, and a shortened vector of the default model.
        EvalConfig("vector-large", Method.VECTOR, model=large, dimensions=3072),
        EvalConfig("hybrid-large", Method.HYBRID, model=large, dimensions=3072),
        EvalConfig("vector-small-512", Method.VECTOR, dimensions=512),
        EvalConfig("hybrid-small-512", Method.HYBRID, dimensions=512),
    ]
    return {config.name: config for config in configs}


PRESETS = _presets()


def with_fake_embeddings(config: EvalConfig) -> EvalConfig:
    """The same configuration on the offline fake provider (tests, dry runs)."""
    return replace(config, model=FAKE_MODEL, dimensions=FAKE_DIMENSIONS)


@dataclass
class QuestionResult:
    question: Question
    hits: list[RetrievedChunk]
    score: QuestionScore | None
    seconds: float


@dataclass
class ConfigResult:
    config: EvalConfig
    questions: list[QuestionResult] = field(default_factory=list)

    def overall(self) -> Summary:
        return summarise([r.score for r in self.questions if r.score is not None])

    def by_category(self) -> dict[Category, Summary]:
        return {
            category: summarise(
                [
                    r.score
                    for r in self.questions
                    if r.score is not None and r.question.category is category
                ]
            )
            for category in Category
            if category is not Category.UNANSWERABLE
        }

    def latency_ms(self) -> dict[str, float]:
        values = sorted(r.seconds * 1000 for r in self.questions)
        if not values:
            return {"p50": 0.0, "p95": 0.0, "max": 0.0}
        p95 = values[min(len(values) - 1, round(0.95 * (len(values) - 1)))]
        return {"p50": statistics.median(values), "p95": p95, "max": values[-1]}


@dataclass
class EmbeddingUsage:
    model: str
    dimensions: int
    provider: str
    calls: int = 0
    inputs: int = 0
    tokens: int = 0


@dataclass
class EvalRun:
    split: Split
    results: list[ConfigResult]
    embedding_usage: list[EmbeddingUsage]


class CoverageError(Exception):
    pass


ProviderFactory = Callable[[str, int], EmbeddingProvider]


async def run_evaluation(
    sessions: async_sessionmaker[AsyncSession],
    dataset: Dataset,
    split: Split,
    configs: Sequence[EvalConfig],
    providers: ProviderFactory,
) -> EvalRun:
    questions = dataset.split(split)
    async with sessions() as session:
        for config in configs:
            await _check_coverage(session, config)

    vectors: dict[tuple[str, int], list[list[float]]] = {}
    usage: list[EmbeddingUsage] = []
    for model, dimensions in sorted(
        {(c.model, c.dimensions) for c in configs if c.method is not Method.KEYWORD}
    ):
        provider = providers(model, dimensions)
        record = EmbeddingUsage(model, dimensions, type(provider).__name__)
        embedded: list[list[float]] = []
        texts = [q.question for q in questions]
        for start in range(0, len(texts), QUERY_BATCH):
            result = await provider.embed(texts[start : start + QUERY_BATCH])
            embedded += result.vectors
            record.calls += 1
            record.inputs += len(result.vectors)
            record.tokens += result.tokens
        vectors[(model, dimensions)] = embedded
        usage.append(record)

    results: list[ConfigResult] = []
    async with sessions() as session:
        for config in configs:
            config_result = ConfigResult(config)
            query_vectors = vectors.get((config.model, config.dimensions))
            for index, question in enumerate(questions):
                started = time.perf_counter()
                hits = await search(
                    session,
                    question.question,
                    method=config.method,
                    k=DEPTH,
                    config=config.retrieval(),
                    query_vector=query_vectors[index] if query_vectors else None,
                )
                seconds = time.perf_counter() - started
                scored = (
                    score([Hit(h.document_id, h.section_slugs) for h in hits], question.relevant)
                    if question.relevant
                    else None
                )
                config_result.questions.append(QuestionResult(question, hits, scored, seconds))
            results.append(config_result)
    return EvalRun(split, results, usage)


async def _check_coverage(session: AsyncSession, config: EvalConfig) -> None:
    chunks = await session.scalar(
        select(func.count()).select_from(KbChunk).where(KbChunk.profile == config.profile)
    )
    if not chunks:
        raise CoverageError(
            f"{config.name}: no chunks for profile {config.profile}; run ingest --profile"
            f" {config.profile} first"
        )
    if config.method is Method.KEYWORD:
        return
    embedded = await session.scalar(
        select(func.count())
        .select_from(KbChunk)
        .join(
            KbEmbedding,
            (KbEmbedding.input_hash == KbChunk.input_hash)
            & (KbEmbedding.model == config.model)
            & (KbEmbedding.dimensions == config.dimensions),
        )
        .where(KbChunk.profile == config.profile)
    )
    if embedded != chunks:
        raise CoverageError(
            f"{config.name}: {embedded} of {chunks} chunks in {config.profile} have a"
            f" {config.model} ({config.dimensions}) embedding; run ingest --profile"
            f" {config.profile} --model {config.model} --dimensions {config.dimensions} first"
        )


# --- Run metadata and guards -------------------------------------------------------


def knowledge_base_fingerprint(documents: Sequence[Document]) -> str:
    """SHA-256 over every document's id and file hash, so a run names its corpus."""
    digest = hashlib.sha256()
    for document in sorted(documents, key=lambda d: d.id):
        digest.update(document.id.encode() + b"\0" + document.source_hash)
    return digest.hexdigest()


def previous_heldout_runs(results_dir: Path, dataset: Dataset) -> list[Path]:
    """Earlier held-out runs on the same dataset version. The held-out set is for one
    final comparison; running it again would let its results steer choices."""
    found: list[Path] = []
    for path in sorted(results_dir.glob("*/run.json")):
        meta = json.loads(path.read_text())
        if meta["split"] == Split.HELDOUT.value and meta["dataset"]["version"] == dataset.version:
            found.append(path.parent)
    return found


@dataclass(frozen=True)
class RunContext:
    command: str
    commit: str
    dirty: bool
    created_at: datetime


def write_run(
    results_dir: Path,
    run: EvalRun,
    dataset: Dataset,
    documents: Sequence[Document],
    context: RunContext,
) -> Path:
    stamp = context.created_at.astimezone(UTC).strftime("%Y-%m-%dT%H%M%SZ")
    folder = results_dir / f"{stamp}_{run.split.value}_{context.commit[:7]}"
    folder.mkdir(parents=True, exist_ok=False)

    questions = dataset.split(run.split)
    meta = {
        "created_at": context.created_at.astimezone(UTC).isoformat(timespec="seconds"),
        "command": context.command,
        "git": {"commit": context.commit, "dirty": context.dirty},
        "split": run.split.value,
        "dataset": {
            "path": str(dataset.path),
            "version": dataset.version,
            "sha256": dataset.sha256,
            "built_how": dataset.built_how,
            "reviewed": dataset.reviewed,
            "reviewed_by": dataset.reviewed_by,
            "reviewed_on": dataset.reviewed_on.isoformat() if dataset.reviewed_on else None,
            "questions": len(questions),
            "scored_questions": sum(1 for q in questions if q.relevant),
            "unanswerable_questions": sum(1 for q in questions if not q.relevant),
        },
        "knowledge_base": {
            "documents": len(documents),
            "sha256": knowledge_base_fingerprint(documents),
        },
        "embedding_usage": [vars(u) for u in run.embedding_usage],
        "configs": [
            {
                **r.config.describe(),
                "overall": _summary_json(r.overall()),
                "by_category": {c.value: _summary_json(s) for c, s in r.by_category().items()},
                "search_latency_ms": r.latency_ms(),
            }
            for r in run.results
        ],
    }
    (folder / "run.json").write_text(json.dumps(meta, indent=2) + "\n")

    with (folder / "per_question.jsonl").open("w") as out:
        for result in run.results:
            for item in result.questions:
                out.write(json.dumps(_question_json(result.config, item)) + "\n")

    (folder / "summary.md").write_text(render_summary(meta))
    return folder


def _summary_json(summary: Summary) -> dict[str, Any]:
    return {
        "questions": summary.questions,
        **{f"recall@{k}": round(summary.recall[k], 4) for k in RECALL_KS},
        "mrr": round(summary.mrr, 4),
        "ndcg@10": round(summary.ndcg, 4),
    }


def _question_json(config: EvalConfig, item: QuestionResult) -> dict[str, Any]:
    record: dict[str, Any] = {
        "config": config.name,
        "id": item.question.id,
        "category": item.question.category.value,
        "question": item.question.question,
        # Each group is a list of alternatives; one of them answers that part.
        "labels": [
            [f"{lb.document}#{lb.section}" for lb in group.labels]
            for group in item.question.relevant
        ],
        "results": [
            {
                "rank": rank,
                "document": hit.document_id,
                "section": hit.section,
                "score": round(hit.score, 6),
                "chunk_id": str(hit.chunk_id),
            }
            for rank, hit in enumerate(item.hits, start=1)
        ],
        "search_ms": round(item.seconds * 1000, 3),
    }
    if item.score is not None:
        record["group_ranks"] = {str(group): rank for group, rank in item.score.group_ranks.items()}
        record["metrics"] = {
            **{f"recall@{k}": item.score.recall[k] for k in RECALL_KS},
            "reciprocal_rank": round(item.score.reciprocal_rank, 4),
            "ndcg@10": round(item.score.ndcg, 4),
        }
    return record


def _metric_row(name: str, summary: dict[str, Any]) -> str:
    cells = [f"{summary[f'recall@{k}']:.3f}" for k in RECALL_KS]
    cells += [f"{summary['mrr']:.3f}", f"{summary['ndcg@10']:.3f}", str(summary["questions"])]
    return f"| {name} | " + " | ".join(cells) + " |"


def render_summary(meta: dict[str, Any]) -> str:
    dataset = meta["dataset"]
    review = (
        f"reviewed by {dataset['reviewed_by']} on {dataset['reviewed_on']}"
        if dataset["reviewed"]
        else "**not yet reviewed**"
    )
    authorship = "All questions and labels were AI-drafted" + (
        f" and reviewed by {dataset['reviewed_by']} on {dataset['reviewed_on']}."
        if dataset["reviewed"]
        else "; **they have not yet been reviewed**."
    )
    header = "| Configuration | Recall@1 | Recall@3 | Recall@5 | Recall@10 | MRR | nDCG@10 | n |"
    rule = "|---|---|---|---|---|---|---|---|"
    lines = [
        f"# Retrieval evaluation: {meta['split']} split",
        "",
        f"- Run: {meta['created_at']}, commit `{meta['git']['commit'][:12]}`"
        + (" (uncommitted changes present)" if meta["git"]["dirty"] else ""),
        f"- Command: `{meta['command']}`",
        f"- Question set: `{dataset['path']}` version {dataset['version']}"
        f" (sha256 `{dataset['sha256'][:12]}`), {review}",
        f"- **Authorship:** {authorship}",
        f"- How the questions were built: {dataset['built_how']}",
        f"- Questions: {dataset['questions']} in this split; {dataset['scored_questions']} scored,"
        f" {dataset['unanswerable_questions']} unanswerable (excluded from the metrics)",
        f"- Knowledge base: {meta['knowledge_base']['documents']} documents"
        f" (sha256 `{meta['knowledge_base']['sha256'][:12]}`)",
    ]
    for item in meta["embedding_usage"]:
        lines.append(
            f"- Query embeddings: {item['model']} ({item['dimensions']} dimensions,"
            f" {item['provider']}): {item['inputs']} inputs in {item['calls']} call(s),"
            f" {item['tokens']} tokens reported"
        )
    lines += ["", "## Overall", "", header, rule]
    lines += [_metric_row(c["name"], c["overall"]) for c in meta["configs"]]
    lines += ["", "## By category", ""]
    for category in [c.value for c in Category if c is not Category.UNANSWERABLE]:
        lines += [f"### {category}", "", header, rule]
        lines += [_metric_row(c["name"], c["by_category"][category]) for c in meta["configs"]]
        lines.append("")
    lines += ["## Search latency (ms, excluding query embedding)", ""]
    lines += ["| Configuration | p50 | p95 | max |", "|---|---|---|---|"]
    for config in meta["configs"]:
        latency = config["search_latency_ms"]
        lines.append(
            f"| {config['name']} | {latency['p50']:.1f} | {latency['p95']:.1f}"
            f" | {latency['max']:.1f} |"
        )
    lines += ["", "## Configurations", ""]
    lines += [
        "- "
        + ", ".join(
            f"{key}: {value}" for key, value in config.items() if not isinstance(value, dict)
        )
        for config in meta["configs"]
    ]
    return "\n".join(lines) + "\n"
