import json
import re
from datetime import UTC, datetime
from pathlib import Path

import pytest
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_knowledge.chunking import DEFAULT_PROFILE
from northwind_knowledge.cli import main
from northwind_knowledge.documents import load_documents
from northwind_knowledge.embeddings import FAKE_MODEL, EmbeddingProvider, FakeEmbeddings
from northwind_knowledge.evaluation.dataset import Split, load_dataset
from northwind_knowledge.evaluation.runner import (
    PRESETS,
    CoverageError,
    RunContext,
    compare_runs,
    refresh_run,
    run_evaluation,
    with_fake_embeddings,
    write_run,
)
from northwind_knowledge.ingest import ingest

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[4]
KNOWLEDGE_BASE = ROOT / "knowledge_base"
DATASET = ROOT / "evals" / "retrieval" / "questions.yaml"
CONFIGS = [with_fake_embeddings(PRESETS[name]) for name in ("keyword", "vector", "hybrid")]

Sessions = async_sessionmaker[AsyncSession]


def _fake(model: str, dimensions: int) -> EmbeddingProvider:
    return FakeEmbeddings(dimensions=dimensions, model=model)


@pytest.fixture
async def ingested(sessions: Sessions) -> None:
    await ingest(
        sessions,
        load_documents(KNOWLEDGE_BASE),
        DEFAULT_PROFILE,
        FAKE_MODEL,
        64,
        FakeEmbeddings(64),
    )


@pytest.mark.usefixtures("ingested")
async def test_run_and_write_results(sessions: Sessions, tmp_path: Path) -> None:
    documents = load_documents(KNOWLEDGE_BASE)
    dataset = load_dataset(DATASET, documents)
    run = await run_evaluation(sessions, dataset, Split.DEV, CONFIGS, _fake)

    dev = dataset.split(Split.DEV)
    scored = [q for q in dev if q.relevant]
    assert [r.config.name for r in run.results] == ["keyword", "vector", "hybrid"]
    assert all(len(r.questions) == len(dev) for r in run.results)
    assert all(r.overall().questions == len(scored) for r in run.results)
    # One embedding pass for all questions, shared by vector and hybrid.
    (usage,) = run.embedding_usage
    assert (usage.model, usage.inputs, usage.calls) == (FAKE_MODEL, len(dev), 1)
    assert usage.tokens > 0

    context = RunContext("uv run northwind-knowledge eval", "a" * 40, False, datetime.now(UTC))
    folder = write_run(tmp_path, run, dataset, documents, context)
    assert folder.name.endswith("_dev_aaaaaaa")
    meta = json.loads((folder / "run.json").read_text())
    assert meta["git"] == {"commit": "a" * 40, "dirty": False}
    assert meta["dataset"]["sha256"] == dataset.sha256
    assert meta["dataset"]["questions"] == len(dev)
    assert [c["name"] for c in meta["configs"]] == ["keyword", "vector", "hybrid"]
    assert "model" not in meta["configs"][0]  # keyword uses no embeddings
    assert set(meta["configs"][2]) >= {"rrf_k", "candidates", "overall", "by_category"}

    records = [
        json.loads(line) for line in (folder / "per_question.jsonl").read_text().splitlines()
    ]
    assert len(records) == 3 * len(dev)
    assert all(len(r["results"]) <= 10 for r in records)
    assert all(("metrics" in r) == bool(r["labels"]) for r in records)

    summary = (folder / "summary.md").read_text()
    assert "All questions and labels were AI-drafted" in summary
    assert "| keyword |" in summary


async def test_missing_embeddings_stop_the_run(sessions: Sessions) -> None:
    documents = load_documents(KNOWLEDGE_BASE)
    dataset = load_dataset(DATASET, documents)
    # Chunks exist, but only for 64 dimensions.
    await ingest(sessions, documents, DEFAULT_PROFILE, FAKE_MODEL, 64, FakeEmbeddings(64))
    other = PRESETS["vector-small-512"]
    with pytest.raises(CoverageError, match="have a text-embedding-3-small \\(512\\) embedding"):
        await run_evaluation(sessions, dataset, Split.DEV, [other], _fake)
    with pytest.raises(CoverageError, match="no chunks for profile sections-2000-plain"):
        await run_evaluation(sessions, dataset, Split.DEV, [PRESETS["vector-plain"]], _fake)


@pytest.fixture
def database(sync_url: URL, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", sync_url.render_as_string(hide_password=False))


def _eval(tmp_path: Path, *extra: str) -> int:
    return main(
        [
            "eval",
            "--provider",
            "fake",
            "--config",
            "keyword",
            "--config",
            "hybrid",
            "--knowledge-base",
            str(KNOWLEDGE_BASE),
            "--results-dir",
            str(tmp_path / "results"),
            "--allow-dirty",
            *extra,
        ]
    )


@pytest.mark.usefixtures("database", "ingested")
def test_eval_command_writes_a_run(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    assert _eval(tmp_path, "--split", "dev", "--dataset", str(DATASET)) == 0
    out = capsys.readouterr().out
    assert "| hybrid |" in out
    (folder,) = (tmp_path / "results").iterdir()
    assert "_dev_" in folder.name
    meta = json.loads((folder / "run.json").read_text())
    assert meta["command"].startswith("uv run northwind-knowledge eval --provider fake")


def _copy_of_dataset(tmp_path: Path, reviewed: bool) -> Path:
    """The real questions with the review fields set, independent of the real file."""
    text = re.sub(r"(?m)^reviewed(_by|_on)?: .*\n", "", DATASET.read_text())
    fields = (
        "reviewed: true\nreviewed_by: test\nreviewed_on: 2026-11-10\n"
        if reviewed
        else "reviewed: false\nreviewed_by: null\nreviewed_on: null\n"
    )
    path = tmp_path / f"questions-{'reviewed' if reviewed else 'unreviewed'}.yaml"
    path.write_text(text.replace("questions:\n", fields + "questions:\n", 1))
    return path


@pytest.mark.usefixtures("database", "ingested")
def test_heldout_needs_confirmation_review_and_a_first_run(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    heldout = ("--split", "heldout")
    unreviewed = str(_copy_of_dataset(tmp_path, reviewed=False))
    assert _eval(tmp_path, *heldout, "--dataset", unreviewed) == 2
    assert "--confirm-heldout" in capsys.readouterr().err

    assert _eval(tmp_path, *heldout, "--dataset", unreviewed, "--confirm-heldout") == 2
    assert "not marked reviewed" in capsys.readouterr().err

    reviewed = str(_copy_of_dataset(tmp_path, reviewed=True))
    arguments = (*heldout, "--dataset", reviewed, "--confirm-heldout")
    assert _eval(tmp_path, *arguments) == 0
    capsys.readouterr()
    # A second held-out run on the same version is refused.
    assert _eval(tmp_path, *arguments) == 2
    assert "already has a held-out run" in capsys.readouterr().err


@pytest.mark.usefixtures("ingested")
async def test_statistics_are_written_and_recomputed_identically(
    sessions: Sessions, tmp_path: Path
) -> None:
    documents = load_documents(KNOWLEDGE_BASE)
    dataset = load_dataset(DATASET, documents)
    run = await run_evaluation(sessions, dataset, Split.DEV, CONFIGS, _fake)
    context = RunContext("uv run northwind-knowledge eval", "b" * 40, False, datetime.now(UTC))
    folder = write_run(tmp_path / "results", run, dataset, documents, context)

    meta = json.loads((folder / "run.json").read_text())
    stats = meta["statistics"]
    assert stats["resamples"] >= 1000
    assert set(stats["intervals"]) == {"keyword", "vector", "hybrid"}
    mrr = stats["intervals"]["vector"]["mrr"]
    assert mrr["low"] <= mrr["mean"] <= mrr["high"]
    assert mrr["mean"] == pytest.approx(meta["configs"][1]["overall"]["mrr"], abs=1e-4)
    assert [(c["a"], c["b"]) for c in stats["comparisons"]] == [
        ("keyword", "vector"),
        ("keyword", "hybrid"),
        ("vector", "hybrid"),
    ]
    pair = stats["comparisons"][0]["mrr"]
    assert pair["wins"] + pair["losses"] + pair["ties"] == stats["comparisons"][0]["questions"]
    summary = (folder / "summary.md").read_text()
    assert "## Uncertainty (95% bootstrap intervals)" in summary
    assert "## Paired comparisons" in summary

    # Recomputing from the saved per-question records gives the same numbers.
    refresh_run(folder, "uv run northwind-knowledge report <run>")
    again = json.loads((folder / "run.json").read_text())["statistics"]
    assert again.pop("computed_by") == "uv run northwind-knowledge report <run>"
    assert again == stats
    assert "Statistics recomputed from `per_question.jsonl`" in (folder / "summary.md").read_text()

    # Two runs compare across folders; a name in both gets its folder as a suffix.
    second = write_run(
        tmp_path / "results",
        run,
        dataset,
        documents,
        RunContext("uv run northwind-knowledge eval", "c" * 40, False, datetime.now(UTC)),
    )
    text = compare_runs([folder, second], "uv run northwind-knowledge compare")
    assert f"| keyword ({folder.name}) |" in text
    assert "| A | B | n |" in text

    other = json.loads((second / "run.json").read_text())
    other["dataset"]["sha256"] = "0" * 64
    (second / "run.json").write_text(json.dumps(other))
    with pytest.raises(ValueError, match="same question set"):
        compare_runs([folder, second], "uv run northwind-knowledge compare")
