"""Pass rates with intervals, comparisons between runs, and the run folder.

Repetitions of one scenario are not independent: a scenario the model finds hard fails
again and again. The interval therefore resamples scenarios, not conversations (a
cluster bootstrap): each scenario contributes its pass rate over its repetitions, and
the percentile bootstrap of the mean of those rates is the interval. With every
scenario repeated equally often, that mean is the overall pass rate. It reuses the
retrieval evaluation's bootstrap (same seed and number of resamples).

At 100% (or 0%) every resample gives the same value, so the interval collapses to a
point, which is not certainty. Those results are also given as k/n with the Wilson
lower (or upper) bound, which treats conversations as independent and so is generous.
"""

import json
import math
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from northwind_knowledge.evaluation.stats import (
    CONFIDENCE,
    RESAMPLES,
    SEED,
    Interval,
    bootstrap_interval,
    paired_comparison,
)

_Z = 1.959964  # two-sided 95%


def wilson(passed: int, n: int) -> tuple[float, float]:
    """The Wilson score interval for passed/n."""
    if n == 0:
        raise ValueError("no conversations")
    p = passed / n
    denominator = 1 + _Z**2 / n
    centre = (p + _Z**2 / (2 * n)) / denominator
    half = _Z * math.sqrt(p * (1 - p) / n + _Z**2 / (4 * n * n)) / denominator
    return max(0.0, centre - half), min(1.0, centre + half)


def scenario_rates(rows: list[dict[str, Any]]) -> dict[str, float]:
    """Each scenario's pass rate over its repetitions."""
    by: dict[str, list[bool]] = defaultdict(list)
    for row in rows:
        by[row["scenario"]].append(bool(row["passed"]))
    return {scenario: sum(v) / len(v) for scenario, v in sorted(by.items())}


@dataclass(frozen=True)
class PassRate:
    passed: int
    conversations: int
    scenarios: int
    interval: Interval
    wilson: tuple[float, float]

    def text(self) -> str:
        i = self.interval
        low, high = self.wilson
        base = f"{self.passed}/{self.conversations} = {i.mean:.3f} [{i.low:.3f}, {i.high:.3f}]"
        if i.low == i.high:
            return f"{base} (Wilson [{low:.3f}, {high:.3f}])"
        return base


def pass_rate(rows: list[dict[str, Any]]) -> PassRate:
    rates = scenario_rates(rows)
    passed = sum(bool(r["passed"]) for r in rows)
    return PassRate(
        passed,
        len(rows),
        len(rates),
        bootstrap_interval(list(rates.values())),
        wilson(passed, len(rows)),
    )


def compare(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> dict[str, Any]:
    """A minus B, paired by scenario (only scenarios present in both)."""
    rates_a, rates_b = scenario_rates(a), scenario_rates(b)
    shared = sorted(rates_a.keys() & rates_b.keys())
    result = paired_comparison([rates_a[s] for s in shared], [rates_b[s] for s in shared])
    d = result.difference
    return {
        "scenarios": len(shared),
        "wins": result.wins,
        "losses": result.losses,
        "ties": result.ties,
        "difference": {"mean": d.mean, "low": d.low, "high": d.high},
        "supported": result.supported,
    }


def statistics(rows: list[dict[str, Any]]) -> dict[str, Any]:
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    overall = pass_rate(rows)
    return {
        "method": "cluster bootstrap over scenarios, percentile",
        "confidence": CONFIDENCE,
        "resamples": RESAMPLES,
        "seed": SEED,
        "overall": _as_dict(overall),
        "by_category": {c: _as_dict(pass_rate(r)) for c, r in sorted(by_category.items())},
    }


def _as_dict(rate: PassRate) -> dict[str, Any]:
    i = rate.interval
    return {
        "passed": rate.passed,
        "conversations": rate.conversations,
        "scenarios": rate.scenarios,
        "rate": i.mean,
        "low": i.low,
        "high": i.high,
        "wilson": list(rate.wilson),
    }


def load_run(folder: Path) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    config = json.loads((folder / "config.json").read_text())
    rows = [json.loads(line) for line in (folder / "conversations.jsonl").read_text().splitlines()]
    return config, rows


def summary(config: dict[str, Any], rows: list[dict[str, Any]]) -> str:
    stats = statistics(rows)
    total = {
        key: sum(r["usage"][key] for r in rows)
        for key in ("input_tokens", "cached_input_tokens", "output_tokens", "embedding_tokens")
    }
    cost = sum(r["cost_usd"] for r in rows)
    worst = sum(r["cost_uncached_usd"] for r in rows)
    resolved = sum(bool(r["passed"]) for r in rows)
    lines = [
        f"# Agent evaluation: {config['suite']} suite, {config['model']}",
        "",
        f"Commit `{config['commit'][:7]}`{' (dirty)' if config['dirty'] else ''},"
        f" started {config['started']}, prompt `{config['prompt_version']}`, reasoning"
        f" effort `{config['reasoning_effort']}`, {config['repetitions']} repetitions of"
        f" {stats['overall']['scenarios']} scenarios. Scenarios and checks:"
        " `evals/agent/` (file checksums in config.json).",
        "",
        "Pass = every deterministic check held and no turn failed. Intervals: 95% cluster"
        " bootstrap over scenarios; where it collapses to a point, the Wilson interval"
        " over conversations is added.",
        "",
        f"**Overall:** {pass_rate(rows).text()}",
        "",
        "| Category | Pass rate |",
        "|---|---|",
    ]
    by_category: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_category[row["category"]].append(row)
    lines += [f"| {c} | {pass_rate(r).text()} |" for c, r in sorted(by_category.items())]
    lines += ["", "| Scenario | Title | Passes | Failure reasons |", "|---|---|---|---|"]
    by_scenario: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        by_scenario[row["scenario"]].append(row)
    for scenario, mine in by_scenario.items():
        reasons = "; ".join(
            f"run {r['repetition']}: {', '.join(r['failures'])}" for r in mine if not r["passed"]
        )
        passes = sum(bool(r["passed"]) for r in mine)
        title = mine[0]["title"].replace("|", "/")
        lines.append(f"| {scenario} | {title} | {passes}/{len(mine)} | {reasons or '-'} |")
    seconds = sorted(t for r in rows for t in r["turn_seconds"])
    median = seconds[len(seconds) // 2] if seconds else 0.0
    per_resolved = f"${worst / resolved:.4f}" if resolved else "n/a (none resolved)"
    lines += [
        "",
        f"Tokens over {len(rows)} conversations: {total['input_tokens']:,} input (of which"
        f" {total['cached_input_tokens']:,} cached), {total['output_tokens']:,} output,"
        f" {total['embedding_tokens']:,} embedding.",
        f"Cost: ${cost:.4f} with cached input at the cached price; ${worst:.4f} with all"
        f" input uncached. Cost per resolved conversation (uncached): {per_resolved}.",
        f"Prices: {config['price_source']}.",
        f"Median time per customer turn: {median:.1f} s.",
        "",
    ]
    return "\n".join(lines)
