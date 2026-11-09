"""Word overlap between questions and their labelled sections: a dataset characteristic.

A question written with the document's own words is easy for keyword search and makes
retrieval look better than it will be with real customers. The overlap of a question
is the share of its content words that also appear in its labelled sections: words
are lowercased, common function words are removed, and a trailing plural `s` is
ignored. The labelled text is the section's chunks (including its heading) plus the
document title; when a question has several labels or alternatives, all of them
count together. Unanswerable questions have no labelled text and are left out.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from northwind_knowledge.chunking import PROFILES, chunk_document
from northwind_knowledge.documents import Document
from northwind_knowledge.evaluation.dataset import Category, Dataset

_WORD = re.compile(r"[a-z0-9]+(?:-[a-z0-9]+)*")
# Common function words, which say nothing about wording overlap.
_STOP_LINES = (
    "a an the and or but if then so of to in on at by for with from as is are was",
    "were be been being it its this that these those i me my we our you your he she",
    "they them their what which who whom when where why how do does did doing done",
    "can could would should will shall may might must have has had having not no",
    "yes there here just about into over after before again all any both each few",
    "more most other some such only own same than too very s t don dont im ive id",
    "ill isnt cant wont didnt doesnt also get got one like ever even every keep",
    "keeps still really",
)
_STOP_WORDS = frozenset(word for line in _STOP_LINES for word in line.split())
# The profile only decides which text a section has; without the header it is the
# section's own text.
_PROFILE = PROFILES["sections-2000-plain"]


def content_words(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP_WORDS and len(w) > 1}


def _normalise(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


@dataclass(frozen=True)
class QuestionOverlap:
    question_id: str
    category: Category
    share: float
    matched: frozenset[str]
    words: frozenset[str]


def question_overlaps(dataset: Dataset, documents: Sequence[Document]) -> list[QuestionOverlap]:
    by_id = {d.id: d for d in documents}
    chunks = {d.id: chunk_document(d, _PROFILE) for d in documents}
    found: list[QuestionOverlap] = []
    for question in dataset.questions:
        if not question.relevant:
            continue
        labelled: list[str] = []
        for group in question.relevant:
            for label in group.labels:
                labelled.append(by_id[label.document].title)
                labelled += [
                    c.text for c in chunks[label.document] if label.section in c.section_slugs
                ]
        vocabulary = {_normalise(w) for w in content_words(" ".join(labelled))}
        words = content_words(question.question)
        matched = {w for w in words if _normalise(w) in vocabulary}
        share = len(matched) / len(words) if words else 0.0
        found.append(
            QuestionOverlap(
                question.id, question.category, share, frozenset(matched), frozenset(words)
            )
        )
    return found


@dataclass(frozen=True)
class OverlapSummary:
    questions: int
    mean: float
    above_60: int


def summarise_overlap(overlaps: Sequence[QuestionOverlap]) -> dict[str, OverlapSummary]:
    """Per category and `all`: mean overlap and how many questions exceed 60%."""
    groups: dict[str, list[float]] = {"all": [o.share for o in overlaps]}
    for overlap in overlaps:
        groups.setdefault(overlap.category.value, []).append(overlap.share)
    return {
        name: OverlapSummary(len(values), sum(values) / len(values), sum(v > 0.6 for v in values))
        for name, values in sorted(groups.items(), key=lambda item: (item[0] == "all", item[0]))
        if values
    }
