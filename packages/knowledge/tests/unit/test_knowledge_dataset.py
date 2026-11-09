import json
from collections import Counter
from pathlib import Path

import pytest

from northwind_knowledge.documents import load_documents
from northwind_knowledge.evaluation.dataset import (
    Category,
    DatasetError,
    Split,
    load_dataset,
)
from northwind_knowledge.evaluation.runner import previous_heldout_runs, render_summary

ROOT = Path(__file__).resolve().parents[4]
DOCUMENTS = load_documents(ROOT / "knowledge_base")
DATASET = ROOT / "evals" / "retrieval" / "questions.yaml"

HEADER = """version: 1
built_how: AI-drafted for a test.
reviewed: false
reviewed_by: null
reviewed_on: null
questions:
"""


def _load(tmp_path: Path, questions: str, header: str = HEADER) -> list[str]:
    path = tmp_path / "questions.yaml"
    path.write_text(header + questions)
    with pytest.raises(DatasetError) as caught:
        load_dataset(path, DOCUMENTS)
    return caught.value.problems


def test_the_real_set_loads_and_every_label_resolves() -> None:
    dataset = load_dataset(DATASET, DOCUMENTS)
    assert len(dataset.questions) >= 100
    assert len({q.id for q in dataset.questions}) == len(dataset.questions)
    assert len(dataset.sha256) == 64


def test_the_split_is_stratified_at_about_thirty_percent() -> None:
    dataset = load_dataset(DATASET, DOCUMENTS)
    for category in Category:
        splits = Counter(q.split for q in dataset.questions if q.category is category)
        share = splits[Split.HELDOUT] / (splits[Split.HELDOUT] + splits[Split.DEV])
        assert 0.2 <= share <= 0.4, (category, splits)


def test_superseded_documents_are_never_labels() -> None:
    dataset = load_dataset(DATASET, DOCUMENTS)
    labelled = {
        label.document for q in dataset.questions for group in q.relevant for label in group.labels
    }
    assert "service-credit-policy-2024" not in labelled


@pytest.mark.parametrize(
    ("entry", "expected"),
    [
        (
            "  - {id: a, question: q, category: identifier, split: dev,"
            " relevant: [{document: nw-g5-error-codes, section: e-999}]}\n",
            "a: label section 'e-999' not found in nw-g5-error-codes",
        ),
        (
            "  - {id: a, question: q, category: identifier, split: dev,"
            " relevant: [{document: service-credit-policy-2024, section: approval}]}\n",
            "a: label document 'service-credit-policy-2024' is not a current document",
        ),
        (
            "  - {id: a, question: q, category: unanswerable, split: dev,"
            " relevant: [{document: autopay, section: autopay-introduction}]}\n",
            "a: an unanswerable question has no labels",
        ),
        (
            "  - {id: a, question: q, category: paraphrase, split: dev, relevant: []}\n",
            "a: an answerable question needs at least one label",
        ),
        (
            "  - {id: a, question: q, category: multi_document, split: dev,"
            " relevant: [{document: autopay, section: setting-up-autopay}]}\n",
            "a: a multi-document question needs two groups in two documents",
        ),
        (
            "  - {id: a, question: q, category: vague, split: test, relevant: []}\n",
            "a: category must be one of",
        ),
    ],
)
def test_invalid_questions_are_rejected(tmp_path: Path, entry: str, expected: str) -> None:
    problems = _load(tmp_path, entry)
    assert any(problem.startswith(expected) for problem in problems), problems


def test_any_of_groups_load(tmp_path: Path) -> None:
    path = tmp_path / "questions.yaml"
    path.write_text(
        HEADER + "  - {id: a, question: q, category: multi_document, split: dev, relevant: ["
        "{any_of: [{document: autopay, section: setting-up-autopay},"
        " {document: payment-methods, section: accepted-methods}]},"
        " {document: late-payments, section: no-late-fee}]}\n"
    )
    (question,) = load_dataset(path, DOCUMENTS).questions
    assert [len(group.labels) for group in question.relevant] == [2, 1]
    assert str(question.relevant[0]) == (
        "autopay#setting-up-autopay | payment-methods#accepted-methods"
    )


@pytest.mark.parametrize(
    ("relevant", "expected"),
    [
        ("[{any_of: [{document: autopay, section: setting-up-autopay}]}]", "any_of needs"),
        (
            "[{any_of: [{document: autopay, section: nope},"
            " {document: autopay, section: setting-up-autopay}]}]",
            "a: label section 'nope' not found in autopay",
        ),
    ],
)
def test_invalid_any_of_groups(tmp_path: Path, relevant: str, expected: str) -> None:
    entry = f"  - {{id: a, question: q, category: paraphrase, split: dev, relevant: {relevant}}}\n"
    problems = _load(tmp_path, entry)
    assert any(expected in problem for problem in problems), problems


def test_duplicate_ids_are_rejected(tmp_path: Path) -> None:
    entry = "  - {id: a, question: q, category: unanswerable, split: dev, relevant: []}\n"
    assert _load(tmp_path, entry * 2) == ["a: duplicate id"]


def test_a_reviewed_set_names_its_reviewer(tmp_path: Path) -> None:
    header = HEADER.replace("reviewed: false", "reviewed: true")
    entry = "  - {id: a, question: q, category: unanswerable, split: dev, relevant: []}\n"
    assert _load(tmp_path, entry, header) == [
        "a reviewed set needs reviewed_by and reviewed_on (YYYY-MM-DD)"
    ]


def test_previous_heldout_runs_are_found_per_version(tmp_path: Path) -> None:
    dataset = load_dataset(DATASET, DOCUMENTS)
    for name, split, version in (
        ("run-a", "dev", dataset.version),
        ("run-b", "heldout", dataset.version),
        ("run-c", "heldout", dataset.version + 1),
    ):
        (tmp_path / name).mkdir()
        meta = {"split": split, "dataset": {"version": version}}
        (tmp_path / name / "run.json").write_text(json.dumps(meta))
    assert previous_heldout_runs(tmp_path, dataset) == [tmp_path / "run-b"]


def _meta(reviewed: bool) -> dict[str, object]:
    return {
        "split": "dev",
        "created_at": "2026-11-09T00:00:00+00:00",
        "command": "uv run northwind-knowledge eval",
        "git": {"commit": "0" * 40, "dirty": False},
        "dataset": {
            "path": "evals/retrieval/questions.yaml",
            "version": 1,
            "sha256": "f" * 64,
            "built_how": "AI-drafted.",
            "reviewed": reviewed,
            "reviewed_by": "the author" if reviewed else None,
            "reviewed_on": "2026-11-10" if reviewed else None,
            "questions": 0,
            "scored_questions": 0,
            "unanswerable_questions": 0,
        },
        "knowledge_base": {"documents": 0, "sha256": "e" * 64},
        "embedding_usage": [],
        "configs": [],
    }


def test_summary_states_authorship_and_review() -> None:
    assert (
        "**Authorship:** All questions and labels were AI-drafted and reviewed by the author"
        " on 2026-11-10." in render_summary(_meta(reviewed=True))
    )
    assert "they have not yet been reviewed" in render_summary(_meta(reviewed=False))
