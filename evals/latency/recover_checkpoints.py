"""Latency breakdown recovered from LangGraph checkpoints, for turns whose traces are gone.

    uv run python evals/latency/recover_checkpoints.py \
        --start 2026-11-12T14:58:00Z --end 2026-11-12T15:09:00Z --model gpt-6.1-sol \
        --out results/latency/<name>

Reads the API database named by `DATABASE_URL` (.env) without writing. For each turn
answered by `--model` in the window, the checkpoints written during the turn (durability
`sync`: one per graph step) give each step's duration, and the step's new messages say
what it was: a model call (a new AI message, with the provider's usage report,
including reasoning tokens), tool calls (new tool messages), or our own code (prepare,
policy gate, finalize). What it cannot give: time to first token per call, and the
request's work before the turn started. Calls no model: free.
"""

import argparse
import asyncio
import json
import statistics
from datetime import datetime
from pathlib import Path
from typing import Any

from langchain_core.messages import AIMessage, ToolMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from agent_core.checkpoints import open_pool
from northwind_api.config import Settings
from northwind_api.evaluation.latency import percentile

TURNS = text(
    "SELECT t.id, t.thread_id, t.started_at, t.finished_at FROM agent_turns t"
    " JOIN messages m ON m.id = t.assistant_message_id"
    " WHERE t.started_at BETWEEN :start AND :end AND m.model = :model"
    " ORDER BY t.started_at"
)


def _step(before: list[Any], after: list[Any]) -> tuple[str, list[Any]]:
    new = after[len(before) :] if len(after) >= len(before) else after
    if any(isinstance(m, AIMessage) for m in new):
        return "model", new
    if any(isinstance(m, ToolMessage) for m in new):
        return "tools", new
    return "own_code", new


async def recover(start: datetime, end: datetime, model: str) -> list[dict[str, Any]]:
    url = Settings().database_url.get_secret_value()
    engine = create_async_engine(url)
    async with engine.connect() as db:
        turns = (await db.execute(TURNS, {"start": start, "end": end, "model": model})).all()
    await engine.dispose()
    pool = open_pool(url)
    await pool.open()
    saver = AsyncPostgresSaver(pool)  # type: ignore[arg-type]
    rows: list[dict[str, Any]] = []
    try:
        for turn in turns:
            config = {"configurable": {"thread_id": str(turn.thread_id), "checkpoint_ns": ""}}
            items = [c async for c in saver.alist(config)]  # type: ignore[arg-type]
            items.sort(key=lambda c: c.checkpoint["ts"])
            window = [
                c
                for c in items
                if turn.started_at <= datetime.fromisoformat(c.checkpoint["ts"]) <= turn.finished_at
            ]
            row: dict[str, Any] = {
                "turn_id": str(turn.id),
                "turn_seconds": (turn.finished_at - turn.started_at).total_seconds(),
                "model": 0.0,
                "tools": 0.0,
                "own_code": 0.0,
                "calls": [],
            }
            earlier = [
                c for c in items if datetime.fromisoformat(c.checkpoint["ts"]) < turn.started_at
            ]
            # The thread's messages before this turn, so earlier turns' replies are not
            # counted as this turn's model calls.
            previous: list[Any] = (
                list(earlier[-1].checkpoint["channel_values"].get("messages", []))
                if earlier
                else []
            )
            last_ts = turn.started_at
            for item in window:
                ts = datetime.fromisoformat(item.checkpoint["ts"])
                messages = list(item.checkpoint["channel_values"].get("messages", []))
                kind, new = _step(previous, messages)
                seconds = (ts - last_ts).total_seconds()
                row[kind] += seconds
                if kind == "model":
                    for message in (m for m in new if isinstance(m, AIMessage)):
                        usage = message.usage_metadata or {}
                        row["calls"].append(
                            {
                                "seconds": round(seconds, 3),
                                "input_tokens": usage.get("input_tokens", 0),
                                "cached_input_tokens": usage.get("input_token_details", {}).get(
                                    "cache_read", 0
                                ),
                                "output_tokens": usage.get("output_tokens", 0),
                                "reasoning_tokens": usage.get("output_token_details", {}).get(
                                    "reasoning", 0
                                ),
                                "tool_calls": [c["name"] for c in message.tool_calls],
                                "api": message.response_metadata.get("object"),
                            }
                        )
                previous, last_ts = messages, ts
            rows.append(row)
    finally:
        await pool.close()
    return rows


def summary(rows: list[dict[str, Any]]) -> str:
    calls = [c for r in rows for c in r["calls"]]
    lines = [
        "| Part of the turn | p50 (s) | p95 (s) | Mean share of the turn |",
        "|---|---|---|---|",
    ]
    for key, label in (
        ("turn_seconds", "Whole turn (start to finish)"),
        ("model", "Model calls"),
        ("tools", "Tool calls"),
        ("own_code", "Our own code (prepare, gate, finalize, checkpoints)"),
    ):
        values = [r[key] for r in rows]
        share = statistics.mean(r[key] / r["turn_seconds"] for r in rows)
        lines.append(
            f"| {label} | {percentile(values, 0.5):.2f} | {percentile(values, 0.95):.2f}"
            f" | {share:.0%} |"
        )
    if calls:
        inputs = sum(c["input_tokens"] for c in calls)
        cached = sum(c["cached_input_tokens"] for c in calls)
        reasoning = [c["reasoning_tokens"] for c in calls]
        lines += [
            "",
            f"Turns: {len(rows)}; model calls: {len(calls)}"
            f" ({len(calls) / len(rows):.2f} per turn); APIs: "
            + ", ".join(sorted({str(c["api"]) for c in calls}))
            + ".",
            f"Per call: duration p50 {percentile([c['seconds'] for c in calls], 0.5):.2f} s,"
            f" p95 {percentile([c['seconds'] for c in calls], 0.95):.2f} s.",
            f"Per call: input tokens mean {inputs / len(calls):.0f} ({cached / inputs:.0%} cached);"
            f" output mean {statistics.mean(c['output_tokens'] for c in calls):.0f};"
            f" reasoning mean {statistics.mean(reasoning):.0f}, max {max(reasoning)}.",
        ]
    return "\n".join(lines) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--start", type=datetime.fromisoformat, required=True)
    parser.add_argument("--end", type=datetime.fromisoformat, required=True)
    parser.add_argument("--model", required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    rows = asyncio.run(recover(args.start, args.end, args.model))
    args.out.mkdir(parents=True, exist_ok=False)
    with (args.out / "checkpoints.jsonl").open("w") as file:
        for row in rows:
            file.write(json.dumps(row) + "\n")
    (args.out / "summary.md").write_text("# Recovered from checkpoints\n\n" + summary(rows))
    print((args.out / "summary.md").read_text())  # noqa: T201 - result of a manual run


if __name__ == "__main__":
    main()
