"""Pooled comparison of latency runs by arm (evals/latency/criteria.md), with cost per turn.

    uv run python evals/latency/compare.py --arm baseline <run> <run> \
        --arm prefetch <run> <run> --out results/latency/<name>.md

Latency comes from each run's `turns.jsonl` (client time to first reply text). Cost per
turn comes from the API database named by `DATABASE_URL` (.env): the stored replies'
`cost_usd` for the runs' turn IDs, read without writing. Calls no model: free.
"""

import argparse
import asyncio
import json
import statistics
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from northwind_api.config import Settings
from northwind_api.evaluation.latency import percentile

COSTS = text(
    "SELECT t.id, coalesce(sum(m.cost_usd), 0) AS cost, coalesce(sum(m.input_tokens), 0) AS input"
    " FROM agent_turns t LEFT JOIN messages m"
    " ON m.thread_id = t.thread_id AND m.role = 'assistant' AND m.id = t.assistant_message_id"
    " WHERE t.id = ANY(:ids) GROUP BY t.id"
)


def _rows(run: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in (run / "turns.jsonl").read_text().splitlines()]


async def _costs(ids: list[str]) -> dict[str, tuple[float, int]]:
    engine = create_async_engine(Settings().database_url.get_secret_value())
    try:
        async with engine.connect() as db:
            found = await db.execute(COSTS, {"ids": [uuid.UUID(i) for i in ids]})
            return {str(r.id): (float(r.cost), int(r.input)) for r in found}
    finally:
        await engine.dispose()


def _line(name: str, rows: list[dict[str, Any]], costs: dict[str, tuple[float, int]]) -> str:
    ttft = [r["client_ttft_seconds"] for r in rows if r["client_ttft_seconds"] is not None]
    answered = sum(
        1 for r in rows if r["turn_status"] == "completed" and "apology" not in r["reply_kinds"]
    )
    cost = [costs[r["turn_id"]][0] for r in rows if r["turn_id"] in costs]
    tokens = [costs[r["turn_id"]][1] for r in rows if r["turn_id"] in costs]
    return (
        f"| {name} | {len(rows)} | {answered} | {percentile(ttft, 0.5):.2f} |"
        f" {percentile(ttft, 0.95):.2f} | {max(ttft):.2f} | ${statistics.mean(cost):.5f} |"
        f" ${sum(cost):.4f} | {statistics.mean(tokens):,.0f} |"
    )


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--arm", nargs="+", action="append", required=True, metavar="NAME RUN")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    arms = {arm[0]: [Path(run) for run in arm[1:]] for arm in args.arm}
    every = {run: _rows(run) for runs in arms.values() for run in runs}
    costs = asyncio.run(_costs([r["turn_id"] for rows in every.values() for r in rows]))
    header = [
        "| Run or arm | Turns | Answered | TTFT p50 (s) | TTFT p95 (s) | Max (s) |"
        " Cost per turn | Cost | Input tokens per turn |",
        "|---|---|---|---|---|---|---|---|---|",
    ]
    lines = ["# Latency comparison", "", *header]
    for runs in arms.values():
        for run in runs:
            lines.append(_line(run.name, every[run], costs))
    lines += ["", "Pooled by arm:", "", *header]
    for name, runs in arms.items():
        lines.append(_line(name, [r for run in runs for r in every[run]], costs))
    args.out.write_text("\n".join(lines) + "\n")
    print(args.out.read_text())  # noqa: T201 - result of a manual run


if __name__ == "__main__":
    main()
