"""The retrieval evaluation set: loading and validation.

Questions are labelled with (document id, section slug) pairs rather than chunk ids,
because chunk ids change whenever chunking changes. Every label must resolve to an
existing section of an existing current document; renaming a heading without
updating the labels fails loudly here instead of silently lowering recall.

A question's `relevant` list holds label groups. A plain `{document, section}` entry
is a group of one; `{any_of: [...]}` is a group of alternatives, any one of which
fully answers that part of the question. A group is found when any of its sections
is retrieved; a question needs every group (a multi-document question has two or
more groups).
"""

import hashlib
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import yaml

from northwind_knowledge.chunking import INTRODUCTION
from northwind_knowledge.documents import Document, Status, headings, slugify

DEFAULT_DATASET = Path("evals/retrieval/questions.yaml")


class Category(StrEnum):
    SINGLE_DOCUMENT = "single_document"
    MULTI_DOCUMENT = "multi_document"
    IDENTIFIER = "identifier"
    PARAPHRASE = "paraphrase"
    UNANSWERABLE = "unanswerable"


class Split(StrEnum):
    DEV = "dev"
    HELDOUT = "heldout"


@dataclass(frozen=True)
class Label:
    document: str
    section: str


@dataclass(frozen=True)
class LabelGroup:
    """Alternative sections, any one of which answers this part of the question."""

    labels: tuple[Label, ...]

    def __str__(self) -> str:
        return " | ".join(f"{label.document}#{label.section}" for label in self.labels)


@dataclass(frozen=True)
class Question:
    id: str
    question: str
    category: Category
    split: Split
    relevant: tuple[LabelGroup, ...]


@dataclass(frozen=True)
class Dataset:
    version: int
    built_how: str
    reviewed: bool
    reviewed_by: str | None
    reviewed_on: date | None
    questions: tuple[Question, ...]
    # SHA-256 of the file, recorded with every run.
    sha256: str
    path: Path

    def split(self, split: Split) -> list[Question]:
        return [q for q in self.questions if q.split is split]


class DatasetError(Exception):
    def __init__(self, problems: list[str]) -> None:
        super().__init__(f"{len(problems)} problem(s) in the evaluation set")
        self.problems = problems


def load_dataset(path: Path, documents: Sequence[Document]) -> Dataset:
    """Loads the set and checks it against the knowledge base. Raises DatasetError."""
    raw = path.read_bytes()
    data = yaml.safe_load(raw)
    problems: list[str] = []
    if not isinstance(data, dict) or not isinstance(data.get("questions"), list):
        raise DatasetError([f"{path}: expected a mapping with a 'questions' list"])

    sections = _sections(documents)
    questions: list[Question] = []
    seen: set[str] = set()
    for entry in data["questions"]:
        question, errors = _question(entry, sections)
        label = entry.get("id") if isinstance(entry, dict) else None
        problems += [f"{label or '?'}: {error}" for error in errors]
        if question is None:
            continue
        if question.id in seen:
            problems.append(f"{question.id}: duplicate id")
        seen.add(question.id)
        questions.append(question)

    version = data.get("version")
    if not isinstance(version, int) or version < 1:
        problems.append("version must be a positive integer")
    built_how = data.get("built_how")
    if not isinstance(built_how, str) or not built_how.strip():
        problems.append("built_how must describe how the set was made")
    reviewed = data.get("reviewed")
    reviewed_by = data.get("reviewed_by")
    reviewed_on = data.get("reviewed_on")
    if not isinstance(reviewed, bool):
        problems.append("reviewed must be true or false")
    elif reviewed and (not isinstance(reviewed_by, str) or not isinstance(reviewed_on, date)):
        problems.append("a reviewed set needs reviewed_by and reviewed_on (YYYY-MM-DD)")
    if problems or not isinstance(version, int):
        raise DatasetError(problems)

    return Dataset(
        version=version,
        built_how=" ".join(str(built_how).split()),
        reviewed=bool(reviewed),
        reviewed_by=reviewed_by if isinstance(reviewed_by, str) else None,
        reviewed_on=reviewed_on if isinstance(reviewed_on, date) else None,
        questions=tuple(questions),
        sha256=hashlib.sha256(raw).hexdigest(),
        path=path,
    )


def _sections(documents: Sequence[Document]) -> dict[str, set[str]]:
    """Section slugs a label may name, per current document."""
    found: dict[str, set[str]] = {}
    for document in documents:
        if document.status is not Status.CURRENT:
            continue
        slugs = {h.slug for h in headings(document.body) if h.level > 1}
        slugs.add(slugify(INTRODUCTION))
        found[document.id] = slugs
    return found


def _question(entry: Any, sections: dict[str, set[str]]) -> tuple[Question | None, list[str]]:
    if not isinstance(entry, dict):
        return None, ["each question must be a mapping"]
    errors: list[str] = []
    qid, text = entry.get("id"), entry.get("question")
    category: Category | None = None
    split: Split | None = None
    if not isinstance(qid, str) or not qid:
        errors.append("id must be a non-empty string")
    if not isinstance(text, str) or not text.strip():
        errors.append("question must be a non-empty string")
    try:
        category = Category(str(entry.get("category")))
    except ValueError:
        errors.append(f"category must be one of: {', '.join(c.value for c in Category)}")
    try:
        split = Split(str(entry.get("split")))
    except ValueError:
        errors.append("split must be 'dev' or 'heldout'")
    groups: list[LabelGroup] = []
    relevant = entry.get("relevant")
    if not isinstance(relevant, list):
        errors.append("relevant must be a list (empty for unanswerable questions)")
        relevant = []
    for item in relevant:
        if isinstance(item, dict) and set(item) == {"any_of"}:
            alternatives = item["any_of"]
            if not isinstance(alternatives, list) or len(alternatives) < 2:
                errors.append("any_of needs a list of at least two labels")
                continue
        else:
            alternatives = [item]
        labels = [_label(alt, sections, errors) for alt in alternatives]
        groups.append(LabelGroup(tuple(lb for lb in labels if lb is not None)))
    every = [label for group in groups for label in group.labels]
    if len(set(every)) != len(every):
        errors.append("duplicate labels")
    if category is not None:
        if category is Category.UNANSWERABLE and groups:
            errors.append("an unanswerable question has no labels")
        if category is not Category.UNANSWERABLE and not groups:
            errors.append("an answerable question needs at least one label")
        if category is Category.MULTI_DOCUMENT and (
            len(groups) < 2 or len({lb.document for lb in every}) < 2
        ):
            errors.append("a multi-document question needs two groups in two documents")
    if errors or category is None or split is None:
        return None, errors
    return Question(str(qid), str(text), category, split, tuple(groups)), []


def _label(item: Any, sections: dict[str, set[str]], errors: list[str]) -> Label | None:
    if not isinstance(item, dict) or set(item) != {"document", "section"}:
        errors.append("each label needs exactly 'document' and 'section'")
        return None
    label = Label(str(item["document"]), str(item["section"]))
    if label.document not in sections:
        errors.append(f"label document {label.document!r} is not a current document")
    elif label.section not in sections[label.document]:
        errors.append(f"label section {label.section!r} not found in {label.document}")
    return label
