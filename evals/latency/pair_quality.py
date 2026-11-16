"""Pairs a quality run with milestone C's, as evals/latency/criteria.md condition 6 says.

    uv run python evals/latency/pair_quality.py <new run> <milestone C run>

Leaves out B1, C8 and T3 on both sides (relaxed in milestone D; the old run cannot be
re-scored), then the paired cluster bootstrap of `agent-eval compare` (new minus old).
Reads the saved runs only: free.
"""

import argparse
import json
from pathlib import Path

from northwind_api.evaluation.report import compare, load_run, scenario_rates

EXCLUDED = frozenset({"B1", "C8", "T3"})


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("new", type=Path)
    parser.add_argument("old", type=Path)
    args = parser.parse_args()
    new = [r for r in load_run(args.new)[1] if r["scenario"] not in EXCLUDED]
    old = [r for r in load_run(args.old)[1] if r["scenario"] not in EXCLUDED]
    print(json.dumps(compare(new, old), indent=1))  # noqa: T201 - result of a manual run
    a, b = scenario_rates(new), scenario_rates(old)
    changed = {s: {"new": a[s], "old": b[s]} for s in a if s in b and a[s] != b[s]}
    print(json.dumps({"changed": changed}, indent=1))  # noqa: T201


if __name__ == "__main__":
    main()
