"""Uncertainty of retrieval metrics: bootstrap intervals and per-question comparisons.

With about 60 scored questions, a metric differs between two configurations partly by
chance: a few questions going one way or the other moves MRR by several points.
Differences are treated as real only when the intervals support them.

- **Bootstrap confidence interval:** resample the questions with replacement many
  times, recompute the mean each time, and take the 2.5th and 97.5th percentiles of
  those means. It shows how much the metric would move with a different draw of
  similar questions.
- **Paired difference:** when two configurations ran on the same questions, each
  resample uses the same questions for both, and the interval is for the difference
  of the means. Because both see identical questions, this is much tighter than
  comparing two separate intervals. A difference whose interval excludes 0 is
  supported by this set; one whose interval includes 0 is not.
- **Wins, losses, ties:** per question, which configuration scored higher.

The seed and the number of resamples are fixed, so the same results always give the
same intervals.
"""

import random
from collections.abc import Sequence
from dataclasses import dataclass

SEED = 20261109
RESAMPLES = 2000
CONFIDENCE = 0.95


@dataclass(frozen=True)
class Interval:
    mean: float
    low: float
    high: float


@dataclass(frozen=True)
class PairedComparison:
    wins: int
    losses: int
    ties: int
    # Mean of a minus mean of b, with its paired bootstrap interval.
    difference: Interval

    @property
    def supported(self) -> bool:
        """True when the interval of the difference excludes 0."""
        return self.difference.low > 0 or self.difference.high < 0


def _percentiles(values: list[float]) -> tuple[float, float]:
    values.sort()
    tail = (1 - CONFIDENCE) / 2
    low = values[int(tail * len(values))]
    high = values[min(len(values) - 1, int((1 - tail) * len(values)))]
    return low, high


def bootstrap_interval(
    values: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED
) -> Interval:
    """Percentile bootstrap interval of the mean, resampling the values."""
    if not values:
        raise ValueError("no values")
    n = len(values)
    # A seeded generator, for reproducible statistics; nothing here is security-related.
    rng = random.Random(seed)  # noqa: S311
    means = [sum(values[rng.randrange(n)] for _ in range(n)) / n for _ in range(resamples)]
    low, high = _percentiles(means)
    return Interval(sum(values) / n, low, high)


def paired_comparison(
    a: Sequence[float], b: Sequence[float], resamples: int = RESAMPLES, seed: int = SEED
) -> PairedComparison:
    """`a` and `b` are per-question values in the same question order."""
    if len(a) != len(b) or not a:
        raise ValueError("paired values must be non-empty and of equal length")
    differences = [x - y for x, y in zip(a, b, strict=True)]
    return PairedComparison(
        wins=sum(d > 0 for d in differences),
        losses=sum(d < 0 for d in differences),
        ties=sum(d == 0 for d in differences),
        difference=bootstrap_interval(differences, resamples, seed),
    )
