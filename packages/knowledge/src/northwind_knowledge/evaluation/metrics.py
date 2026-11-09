"""Retrieval metrics over labelled questions.

A question's labels are groups of (document, section) pairs; see dataset.py. A
retrieved chunk covers a label when it belongs to that document and its section slugs
include the label's section (a chunk lists the slugs of the sections it belongs to or
contains, see chunking.py). A group is found at the rank of the first chunk covering
any of its labels, and counts once, however many matching chunks appear: three chunks
of one section, or two alternative sections, are one answer, not several.

- Recall@k: the share of a question's groups found in the top k. For a question with
  one group it is 1 or 0; a multi-document question with two groups scores 0.5 if
  only one is found.
- MRR (mean reciprocal rank): 1 / the rank of the first chunk that finds any group,
  0 if none is in the top 10. It rewards putting an answer first.
- nDCG@10: discounted cumulative gain with binary relevance per group, normalised by
  the best possible ordering. Each found group adds 1 / log2(rank + 1).

Unanswerable questions have no labels and are left out of all three.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from northwind_knowledge.evaluation.dataset import Label, LabelGroup

RECALL_KS = (1, 3, 5, 10)
DEPTH = 10


@dataclass(frozen=True)
class Hit:
    """The parts of a retrieved chunk the metrics need."""

    document_id: str
    section_slugs: tuple[str, ...]


@dataclass(frozen=True)
class QuestionScore:
    # Rank (1-based) at which each group was first found, None if not in the top 10.
    group_ranks: dict[LabelGroup, int | None]
    recall: dict[int, float]
    reciprocal_rank: float
    ndcg: float


def covers(hit: Hit, label: Label) -> bool:
    return hit.document_id == label.document and label.section in hit.section_slugs


def score(hits: Sequence[Hit], groups: Sequence[LabelGroup]) -> QuestionScore:
    """Metrics for one question. `hits` is the ranked result list, best first."""
    if not groups:
        raise ValueError("unanswerable questions are not scored")
    top = list(hits[:DEPTH])
    ranks: dict[LabelGroup, int | None] = {
        group: next(
            (
                i
                for i, hit in enumerate(top, start=1)
                if any(covers(hit, label) for label in group.labels)
            ),
            None,
        )
        for group in groups
    }
    found = [rank for rank in ranks.values() if rank is not None]
    recall = {k: sum(1 for rank in found if rank <= k) / len(groups) for k in RECALL_KS}
    reciprocal_rank = 1.0 / min(found) if found else 0.0
    dcg = sum(1.0 / math.log2(rank + 1) for rank in found)
    ideal = sum(1.0 / math.log2(i + 1) for i in range(1, min(len(groups), DEPTH) + 1))
    return QuestionScore(ranks, recall, reciprocal_rank, dcg / ideal)


@dataclass(frozen=True)
class Summary:
    questions: int
    recall: dict[int, float]
    mrr: float
    ndcg: float


def summarise(scores: Sequence[QuestionScore]) -> Summary:
    """Means over questions. An empty list gives zeros with `questions` = 0."""
    n = len(scores)
    if n == 0:
        return Summary(0, dict.fromkeys(RECALL_KS, 0.0), 0.0, 0.0)
    return Summary(
        questions=n,
        recall={k: sum(s.recall[k] for s in scores) / n for k in RECALL_KS},
        mrr=sum(s.reciprocal_rank for s in scores) / n,
        ndcg=sum(s.ndcg for s in scores) / n,
    )
