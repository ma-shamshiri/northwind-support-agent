from pathlib import Path

import pytest

from northwind_knowledge.documents import load_documents
from northwind_knowledge.evaluation.dataset import load_dataset
from northwind_knowledge.evaluation.overlap import (
    content_words,
    question_overlaps,
    summarise_overlap,
)

ROOT = Path(__file__).resolve().parents[4]
DOCUMENTS = load_documents(ROOT / "knowledge_base")

SET = """version: 1
built_how: test
reviewed: false
reviewed_by: null
reviewed_on: null
questions:
  - {id: echo, question: "When are invoices issued?", category: single_document, split: dev,
     relevant: [{document: billing-cycle-and-due-dates, section: when-invoices-are-issued}]}
  - {id: chat, question: "what day does my bill come out", category: single_document,
     split: dev,
     relevant: [{document: billing-cycle-and-due-dates, section: when-invoices-are-issued}]}
  - {id: none, question: "do you sell phones", category: unanswerable, split: dev, relevant: []}
"""


def test_content_words_drop_function_words() -> None:
    assert content_words("When is the payment due, and how do I pay?") == {"payment", "due", "pay"}


def test_overlap_of_echoing_and_customer_wording(tmp_path: Path) -> None:
    path = tmp_path / "questions.yaml"
    path.write_text(SET)
    overlaps = {
        o.question_id: o for o in question_overlaps(load_dataset(path, DOCUMENTS), DOCUMENTS)
    }
    # "invoices" matches the section's "invoice" (plural s ignored); "issued" matches.
    assert overlaps["echo"].words == {"invoices", "issued"}
    assert overlaps["echo"].share == 1.0
    # The documents say "invoice", not "bill"; none of these words appear.
    assert overlaps["chat"].share == 0.0
    # Unanswerable questions have no labelled text and are left out.
    assert "none" not in overlaps

    summary = summarise_overlap(list(overlaps.values()))
    assert list(summary) == ["single_document", "all"]
    assert summary["all"].mean == pytest.approx(0.5)
    assert summary["all"].above_60 == 1
