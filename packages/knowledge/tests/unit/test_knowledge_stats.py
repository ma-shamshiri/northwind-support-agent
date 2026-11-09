import pytest

from northwind_knowledge.evaluation.stats import (
    RESAMPLES,
    bootstrap_interval,
    paired_comparison,
)


def test_interval_is_deterministic_and_contains_the_mean() -> None:
    values = [1.0, 0.0, 1.0, 1.0, 0.5, 0.0, 1.0, 0.25]
    first = bootstrap_interval(values)
    assert first == bootstrap_interval(values)
    assert first.mean == pytest.approx(sum(values) / len(values))
    assert first.low <= first.mean <= first.high
    assert 0.0 <= first.low < first.high <= 1.0
    assert RESAMPLES >= 1000


def test_constant_values_have_no_spread() -> None:
    interval = bootstrap_interval([0.5] * 20)
    assert (interval.mean, interval.low, interval.high) == (0.5, 0.5, 0.5)


def test_more_questions_give_a_narrower_interval() -> None:
    few = bootstrap_interval([1.0, 0.0] * 10)
    many = bootstrap_interval([1.0, 0.0] * 200)
    assert (many.high - many.low) < (few.high - few.low)


def test_paired_comparison_counts_and_supports_a_clear_difference() -> None:
    a = [1.0] * 30 + [0.5] * 10
    b = [0.0] * 30 + [0.5] * 10
    result = paired_comparison(a, b)
    assert (result.wins, result.losses, result.ties) == (30, 0, 10)
    assert result.difference.mean == pytest.approx(0.75)
    assert result.supported


def test_paired_comparison_does_not_support_noise() -> None:
    # Equal wins and losses: the difference interval straddles zero.
    a = [1.0, 0.0] * 15
    b = [0.0, 1.0] * 15
    result = paired_comparison(a, b)
    assert (result.wins, result.losses, result.ties) == (15, 15, 0)
    assert result.difference.low < 0 < result.difference.high
    assert not result.supported


def test_paired_values_must_match() -> None:
    with pytest.raises(ValueError, match="equal length"):
        paired_comparison([1.0], [1.0, 0.0])
