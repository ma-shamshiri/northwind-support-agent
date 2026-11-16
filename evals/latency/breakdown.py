"""Latency breakdown of a measurement run (evals/latency/criteria.md), from its traces.

    uv run python evals/latency/breakdown.py --run results/latency/<name> \
        [--grafana http://127.0.0.1:3001]

Reads the run's `turns.jsonl` (written by evals/slo/measure.py, with a `turn_id` per
turn), finds each turn's trace in Tempo through Grafana's data source proxy, saves the
raw traces to `traces/<turn_id>.json` (Tempo keeps them only 48 hours) and writes
`breakdown.jsonl` and `breakdown.md`. Calls no model: free. With `--offline`, reads
the saved traces instead of Tempo.
"""

import argparse
import dataclasses
import json
import time
from pathlib import Path
from typing import Any

import httpx

from northwind_api.evaluation.latency import breakdown, parse_trace, render

TEMPO = "/api/datasources/proxy/uid/tempo"
# Tempo's search window: the run happened at most this long ago.
SEARCH_HOURS = 48
SEARCH_ATTEMPTS = 6


def _fetch(client: httpx.Client, turn_id: str) -> dict[str, Any]:
    # Tempo makes a trace searchable some seconds after its spans arrive.
    for attempt in range(SEARCH_ATTEMPTS):
        now = int(time.time())
        found = client.get(
            f"{TEMPO}/api/search",
            params={
                "q": f'{{ span.northwind.turn.id = "{turn_id}" }}',
                "start": now - SEARCH_HOURS * 3600,
                "end": now,
                "limit": 5,
            },
        )
        found.raise_for_status()
        traces = found.json().get("traces", [])
        if traces or attempt == SEARCH_ATTEMPTS - 1:
            break
        time.sleep(5)
    if len(traces) != 1:
        raise RuntimeError(f"turn {turn_id}: {len(traces)} traces found")
    trace = client.get(f"{TEMPO}/api/traces/{traces[0]['traceID']}")
    trace.raise_for_status()
    document: dict[str, Any] = trace.json()
    return document


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--run", type=Path, required=True)
    parser.add_argument("--grafana", default="http://127.0.0.1:3001")
    parser.add_argument("--offline", action="store_true")
    args = parser.parse_args()
    rows = [json.loads(line) for line in (args.run / "turns.jsonl").read_text().splitlines()]
    saved = args.run / "traces"
    saved.mkdir(exist_ok=True)
    results = []
    with httpx.Client(base_url=args.grafana, timeout=30) as client:
        for row in rows:
            path = saved / f"{row['turn_id']}.json"
            if args.offline:
                document = json.loads(path.read_text())
            else:
                document = _fetch(client, row["turn_id"])
                path.write_text(json.dumps(document) + "\n")
            results.append(breakdown(row["turn_id"], parse_trace(document)))
    with (args.run / "breakdown.jsonl").open("w") as file:
        for result in results:
            file.write(json.dumps(dataclasses.asdict(result)) + "\n")
    (args.run / "breakdown.md").write_text(
        "# Latency breakdown (server side)\n\n" + render(results)
    )
    print((args.run / "breakdown.md").read_text())  # noqa: T201 - result of a manual run


if __name__ == "__main__":
    main()
