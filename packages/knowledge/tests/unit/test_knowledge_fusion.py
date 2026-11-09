import uuid

import pytest

from northwind_knowledge.retrieval import fuse

A, B, C, D = (uuid.UUID(int=i) for i in range(1, 5))


def test_rrf_scores_by_hand() -> None:
    # keyword: A, B, C; vector: B, D. With k = 60:
    #   A = 1/61, B = 1/62 + 1/61, C = 1/63, D = 1/62
    fused = fuse([[A, B, C], [B, D]], rrf_k=60)
    assert [item for item, _ in fused] == [B, A, D, C]
    scores = dict(fused)
    assert scores[B] == pytest.approx(1 / 62 + 1 / 61)
    assert scores[A] == pytest.approx(1 / 61)
    assert scores[D] == pytest.approx(1 / 62)
    assert scores[C] == pytest.approx(1 / 63)


def test_ties_break_by_best_rank_then_list_order() -> None:
    # A and B each appear once at rank 1: equal scores, A's list comes first.
    assert [item for item, _ in fuse([[A], [B]], rrf_k=60)] == [A, B]
    # C, second in both lists (2/62), beats D and A, each first in one list (1/61).
    fused = fuse([[D, C], [A, C]], rrf_k=60)
    assert fused[0][0] == C


def test_smaller_k_rewards_top_ranks_more() -> None:
    # With k = 0, rank 1 alone (1.0) beats ranks 2 and 3 together (0.83).
    assert fuse([[A, B], [C, D, B]], rrf_k=0)[0][0] == A
    # With k = 60 the item found by both lists wins.
    assert fuse([[A, B], [C, D, B]], rrf_k=60)[0][0] == B


def test_empty_lists() -> None:
    assert fuse([[], []], rrf_k=60) == []
