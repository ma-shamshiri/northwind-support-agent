"""Summarizes one load-test run (evals/load/run.sh) per stage, from its raw logs.

    uv run python evals/load/report.py results/load/<run>

Reads run.json, turns.jsonl (one line per turn and booking, from the Locust file) and
cluster.jsonl (the recorder); writes summary.md next to them. Percentiles are
nearest-rank over every turn that completed within the stage, not Locust's rolling
windows. No network, no cost.
"""

import json
import math
import sys
from collections import Counter
from pathlib import Path
from typing import Any


def _lines(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]


def percentile(values: list[float], share: float) -> float | None:
    """Nearest-rank percentile, None for no values."""
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def _ms(value: float | None) -> str:
    return "-" if value is None else f"{value * 1000:.0f}"


def _stage(at: float, run: dict[str, Any]) -> int | None:
    index = int((at - run["started_at"]) // run["stage_seconds"])
    return index if 0 <= index < len(run["stages"]) else None


def summarize(folder: Path) -> str:
    run = json.loads((folder / "run.json").read_text())
    entries = _lines(folder / "turns.jsonl")
    samples = _lines(folder / "cluster.jsonl")
    stages = run["stages"]
    lines = [
        f"# Load test {folder.name}",
        "",
        f"Commit `{run['commit'][:7]}`{' (uncommitted changes)' if run['dirty'] else ''}, "
        f"overlay `{run['overlay']}`, stages {stages} users, {run['stage_seconds']:.0f} s each.",
        "Times are from sending a message, measured by the client on the same laptop.",
        "",
        "## Turns per stage",
        "",
        "| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms "
        "| first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    for index, users in enumerate(stages):
        turns = [e for e in entries if e["kind"] == "turn" and _stage(e["at"], run) == index]
        done = [t for t in turns if t["outcome"] == "completed"]

        def trio(key: str, done: list[dict[str, Any]] = done) -> str:
            values = [t[key] for t in done if key in t]
            return " / ".join(_ms(percentile(values, q)) for q in (0.5, 0.95, 0.99))

        lines.append(
            f"| {users} | {len(done)} | {len(done) / run['stage_seconds']:.2f} "
            f"| {len(turns) - len(done)} | {trio('started_s')} | {trio('first_text_s')} "
            f"| {trio('completed_s')} | {sum(t.get('restarted', 0) for t in turns)} "
            f"| {sum(t.get('resumed', 0) for t in turns)} |"
        )
    failures = Counter(
        e["outcome"] for e in entries if e["kind"] == "turn" and e["outcome"] != "completed"
    )
    bookings = [e for e in entries if e["kind"] == "booking"]
    executed = [b["executed_s"] for b in bookings if b["status"] == "executed"]
    others = dict(Counter(b["status"] for b in bookings if b["status"] != "executed"))
    lines += [
        "",
        f"Failed turns by outcome: {dict(failures) or 'none'}.",
        f"Bookings: {len(bookings)}, executed {len(executed)}, "
        f"other {others or 'none'}; "
        f"from the 'yes' turn's end to executed p50 {_ms(percentile(executed, 0.5))} ms, "
        f"p95 {_ms(percentile(executed, 0.95))} ms.",
        "",
        "## Cluster per stage (maximum over the stage's samples)",
        "",
        "| Users | API replicas | API CPU % of request | API memory MiB (largest pod) "
        "| Postgres connections | Redis ops/s | Open streams | Node memory MiB "
        "| Laptop free MiB (min) | Laptop load 1m |",
        "|---|---|---|---|---|---|---|---|---|---|",
    ]
    for index, users in enumerate(stages):
        stage = [s for s in samples if _stage(s["at"], run) == index]

        def peak(values: list[Any]) -> str:
            numbers = [v for v in values if isinstance(v, int | float)]
            return f"{max(numbers):.0f}" if numbers else "-"

        api_memory = [
            p["memory_mi"] for s in stage for n, p in s["pods"].items() if n.startswith("api-")
        ]
        free = [s["laptop"]["available_mi"] for s in stage]
        lines.append(
            f"| {users} | {peak([s['hpa'].get('replicas') for s in stage])} "
            f"| {peak([s['hpa'].get('cpu_percent') for s in stage])} | {peak(api_memory)} "
            f"| {peak([s['postgres_connections'] for s in stage])} "
            f"| {peak([s['redis'].get('instantaneous_ops_per_sec') for s in stage])} "
            f"| {peak([s['open_streams'] for s in stage])} "
            f"| {peak([s['node_memory_mi'] for s in stage])} "
            f"| {min(free) if free else '-'} | {peak([s['laptop']['load_1m'] for s in stage])} |"
        )
    lines += ["", "## Autoscaler", ""]
    previous = None
    for sample in samples:
        replicas = sample["hpa"].get("replicas")
        if replicas != previous:
            offset = sample["at"] - run["started_at"]
            lines.append(
                f"- {offset:6.0f} s: {replicas} replicas (CPU {sample['hpa'].get('cpu_percent')}%)"
            )
            previous = replicas
    return "\n".join(lines) + "\n"


def main() -> None:
    folder = Path(sys.argv[1])
    (folder / "summary.md").write_text(summarize(folder))
    sys.stdout.write((folder / "summary.md").read_text())


if __name__ == "__main__":
    main()
