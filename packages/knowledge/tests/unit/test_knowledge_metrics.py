"""Metrics checked against small examples worked out by hand."""

import math

import pytest

from northwind_knowledge.evaluation.dataset import Label, LabelGroup
from northwind_knowledge.evaluation.metrics import Hit, score, summarise

RESET = LabelGroup((Label("router-guide", "factory-reset"),))
BILLING = LabelGroup((Label("billing", "due-dates"),))
# Either section fully answers: one group of two alternatives.
RESET_ANY = LabelGroup((Label("router-guide", "factory-reset"), Label("faq", "resetting")))


def _hit(document: str, *slugs: str) -> Hit:
    return Hit(document, slugs)


OTHER = _hit("other", "intro")


def test_single_label_found_at_rank_three() -> None:
    result = score([OTHER, OTHER, _hit("router-guide", "factory-reset"), OTHER], [RESET])
    assert result.group_ranks == {RESET: 3}
    assert result.recall == {1: 0.0, 3: 1.0, 5: 1.0, 10: 1.0}
    assert result.reciprocal_rank == pytest.approx(1 / 3)
    # DCG = 1/log2(4) = 0.5; ideal = 1/log2(2) = 1.
    assert result.ndcg == pytest.approx(0.5)


def test_label_counts_once_however_many_of_its_chunks_appear() -> None:
    reset = _hit("router-guide", "factory-reset")
    result = score([reset, reset, reset], [RESET])
    assert result.group_ranks == {RESET: 1}
    assert result.ndcg == pytest.approx(1.0)


def test_same_section_name_in_another_document_does_not_count() -> None:
    result = score([_hit("other-guide", "factory-reset")], [RESET])
    assert result.group_ranks == {RESET: None}
    assert (result.reciprocal_rank, result.ndcg) == (0.0, 0.0)


def test_chunk_covering_a_parent_section_counts() -> None:
    # A '###' chunk lists its parent '##' slug, and a whole '##' chunk lists its '###'
    # slugs; either way it covers a label on either.
    result = score([_hit("router-guide", "factory-reset", "steps")], [RESET])
    assert result.group_ranks == {RESET: 1}


def test_multi_document_question_partially_found() -> None:
    # RESET at rank 2, BILLING not in the top 10.
    result = score([OTHER, _hit("router-guide", "factory-reset")], [RESET, BILLING])
    assert result.recall == {1: 0.0, 3: 0.5, 5: 0.5, 10: 0.5}
    assert result.reciprocal_rank == pytest.approx(0.5)
    # DCG = 1/log2(3); ideal for two labels = 1/log2(2) + 1/log2(3).
    expected = (1 / math.log2(3)) / (1 + 1 / math.log2(3))
    assert result.ndcg == pytest.approx(expected)


def test_only_the_top_ten_count() -> None:
    hits = [OTHER] * 10 + [_hit("router-guide", "factory-reset")]
    result = score(hits, [RESET])
    assert result.group_ranks == {RESET: None}
    assert result.recall[10] == 0.0


def test_unanswerable_questions_are_not_scored() -> None:
    with pytest.raises(ValueError, match="not scored"):
        score([OTHER], [])


def test_summary_is_the_mean() -> None:
    first = score([_hit("router-guide", "factory-reset")], [RESET])  # rank 1
    second = score([OTHER, OTHER, OTHER, OTHER, _hit("billing", "due-dates")], [BILLING])  # 5
    summary = summarise([first, second])
    assert summary.questions == 2
    assert summary.recall == {1: 0.5, 3: 0.5, 5: 1.0, 10: 1.0}
    assert summary.mrr == pytest.approx((1 + 1 / 5) / 2)
    assert summary.ndcg == pytest.approx((1 + 1 / math.log2(6)) / 2)
    assert summarise([]).questions == 0


def test_any_of_group_is_found_by_its_first_alternative() -> None:
    # The FAQ alternative at rank 2 answers; the guide at rank 4 adds nothing.
    hits = [OTHER, _hit("faq", "resetting"), OTHER, _hit("router-guide", "factory-reset")]
    result = score(hits, [RESET_ANY])
    assert result.group_ranks == {RESET_ANY: 2}
    assert result.recall == {1: 0.0, 3: 1.0, 5: 1.0, 10: 1.0}
    assert result.reciprocal_rank == pytest.approx(0.5)
    # One group: ideal DCG is 1, so nDCG = 1/log2(3).
    assert result.ndcg == pytest.approx(1 / math.log2(3))


def test_alternatives_count_once_even_when_both_are_retrieved() -> None:
    hits = [_hit("router-guide", "factory-reset"), _hit("faq", "resetting")]
    result = score(hits, [RESET_ANY])
    assert result.ndcg == pytest.approx(1.0)
    assert result.recall[1] == 1.0


def test_every_group_is_needed() -> None:
    # Multi-document: an any-of group found at rank 1, the billing group missing.
    result = score([_hit("faq", "resetting")], [RESET_ANY, BILLING])
    assert result.recall[10] == 0.5
    assert result.reciprocal_rank == 1.0
    assert result.ndcg == pytest.approx(1 / (1 + 1 / math.log2(3)))
