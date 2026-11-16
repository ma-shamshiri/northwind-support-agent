"""SLO measurement run (evals/slo/criteria.md): 20 customer turns through a running API.

    uv run python evals/slo/measure.py --api http://127.0.0.1:8000 --out results/slo/<name>

PAID when the API uses a real model. Writes `turns.jsonl` (one line per turn: turn ID,
timings, status and reply kinds, no message text) and `summary.md`. The server-side TTFT
and turn duration come from the API's own metrics, read afterwards from Prometheus.
"""

import argparse
import asyncio
import json
import math
import time
import uuid
from pathlib import Path
from typing import Any

import httpx

SCENARIOS = (
    "billing_question",
    "evening_disconnects",
    "area_outage",
    "near_credit_limit",
    "booked_visit",
)
MESSAGES = (
    "Which plan am I on, and how fast is it?",
    "Why is my latest bill the amount it is?",
    "Is anything wrong with my connection right now?",
    "Do I have a technician visit coming up?",
)
# With --knowledge (milestone E latency runs): one troubleshooting or policy question
# per scenario, answered from the knowledge base, after the four account questions.
# The SLO measurement itself stays the 20 account turns above.
KNOWLEDGE_MESSAGES = (
    "My Wi-Fi is weak in the upstairs bedroom. What can I try?",
    "How do I restart my gateway without losing my settings?",
    "What does the service credit policy say about outages?",
    "What happens if I miss a technician appointment?",
    "What do the lights on my fibre terminal mean?",
)
# Below the default rate limit of a burst of 6 and 3 per minute per session.
PAUSE_SECONDS = 2.0


async def _turn(
    client: httpx.AsyncClient, auth: dict[str, str], thread: str, content: str
) -> dict[str, Any]:
    started = time.monotonic()
    first_delta: float | None = None
    turn_id: str | None = None
    completed: dict[str, Any] | None = None
    event = ""
    async with client.stream(
        "POST",
        f"/v1/threads/{thread}/messages",
        json={"client_message_id": str(uuid.uuid4()), "content": content},
        headers=auth | {"Accept": "text/event-stream"},
        timeout=120,
    ) as response:
        status = response.status_code
        async for line in response.aiter_lines():
            if line.startswith("event: "):
                event = line.removeprefix("event: ")
            elif line.startswith("data: "):
                if event == "turn.started" and turn_id is None:
                    turn_id = json.loads(line.removeprefix("data: ")).get("turn_id")
                if event == "reply.delta" and first_delta is None:
                    first_delta = time.monotonic() - started
                if event == "turn.completed":
                    completed = json.loads(line.removeprefix("data: "))
    replies = (completed or {}).get("replies", [])
    return {
        # Joins the turn to its trace (evals/latency/breakdown.py) and its database rows.
        "turn_id": turn_id,
        "http_status": status,
        "client_ttft_seconds": round(first_delta, 3) if first_delta is not None else None,
        "client_turn_seconds": round(time.monotonic() - started, 3),
        "turn_status": (completed or {}).get("status"),
        "reply_kinds": [reply["kind"] for reply in replies],
    }


def _percentile(values: list[float], share: float) -> float:
    """Nearest-rank percentile."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


async def run(api: str, *, knowledge: bool = False) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    async with httpx.AsyncClient(base_url=api) as client:
        for number, scenario in enumerate(SCENARIOS):
            created = await client.post("/v1/sessions/demo", json={"scenario": scenario})
            created.raise_for_status()
            auth = {"Authorization": f"Bearer {created.json()['token']}"}
            thread = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
            messages = list(MESSAGES)
            if knowledge:
                messages.append(KNOWLEDGE_MESSAGES[number])
            for index, content in enumerate(messages):
                result = await _turn(client, auth, thread, content)
                row = {"scenario": scenario, "message": index} | result
                rows.append(row)
                print(json.dumps(row))  # noqa: T201 - progress of a manual run
                await asyncio.sleep(PAUSE_SECONDS)
    return rows


def write(out: Path, rows: list[dict[str, Any]]) -> None:
    with (out / "turns.jsonl").open("w") as file:
        for row in rows:
            file.write(json.dumps(row) + "\n")
    answered = [
        r for r in rows if r["turn_status"] == "completed" and "apology" not in r["reply_kinds"]
    ]
    ttfts = [r["client_ttft_seconds"] for r in rows if r["client_ttft_seconds"] is not None]
    summary = [
        "# SLO measurement run (client side)",
        "",
        f"Turns: {len(rows)}; answered without apology: {len(answered)}.",
    ]
    if ttfts:
        p50, p95 = _percentile(ttfts, 0.5), _percentile(ttfts, 0.95)
        summary.append(
            f"Client TTFT: p50 {p50:.2f} s, p95 {p95:.2f} s, max {max(ttfts):.2f} s"
            f" ({len(ttfts)} turns with reply text)."
        )
    (out / "summary.md").write_text("\n".join(summary) + "\n")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--knowledge", action="store_true", help="add 5 knowledge turns")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    write(args.out, asyncio.run(run(args.api, knowledge=args.knowledge)))


if __name__ == "__main__":
    main()
