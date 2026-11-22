"""Load test of the API in scripted demo mode (evals/load/criteria.md, decision 48).

    uv sync --group load
    LOAD_LOG=results/load/<run>/turns.jsonl uv run --group load locust \\
        -f evals/load/locustfile.py --headless --host http://api.northwind.localhost:8080 \\
        --csv results/load/<run>/locust --csv-full-history

Free: the API must run with AGENT_SCRIPTED_DEMO=true (checked before the first user
starts). It measures our own system (streams, database, Redis, the backoffice), not a
model's speed: the scripted model answers at once.

Each simulated customer starts a demo session and has one conversation per iteration,
as a browser would: every turn's events are read as they arrive, a stream that breaks
is resumed with Last-Event-ID, and a message the server refuses for a moment (503
shutting_down, 409 turn_in_progress) is sent again with the same client_message_id.
Three in four conversations troubleshoot (three turns with tool calls); one in four
books a technician visit (the slots, a choice, "yes"), a side effect in the backoffice
that the game days check for duplicates.

Timings go to Locust's statistics as named entries ("turn: started", "turn: first
reply text", "turn: completed", "booking: executed"); `LOAD_LOG` (optional) gets one
line per turn and per booking with IDs and outcomes, never message text.
"""

import json
import os
import random
import threading
import time
import uuid
from collections.abc import Iterator
from typing import Any

import requests
from locust import HttpUser, LoadTestShape, between, events, task
from locust.env import Environment

TROUBLESHOOTING = (
    ("evening_disconnects", "My internet drops every evening around eight."),
    ("area_outage", "Is there an outage in my area?"),
    ("billing_question", "Why is my bill higher this month?"),
)
BOOKING = ("Can I book a technician visit?", "The first one, please.", "Yes, please do.")
# Between turns: a customer reading the reply. Below the message rate limit (a burst
# of 6, then 3 a minute per session) for these 3-turn conversations.
THINK_SECONDS = 1.0
RESUME_ATTEMPTS = 3
RETRY_ATTEMPTS = 5
STREAM_TIMEOUT_SECONDS = 120
BOOKING_TIMEOUT_SECONDS = 60
FINAL = {"executed", "failed", "rejected", "cancelled", "expired"}

_log_lock = threading.Lock()


def _log(entry: dict[str, Any]) -> None:
    path = os.environ.get("LOAD_LOG")
    if not path:
        return
    line = json.dumps(entry | {"at": round(time.time(), 3)})
    with _log_lock, open(path, "a", encoding="utf-8") as file:  # noqa: PTH123
        file.write(line + "\n")


@events.test_start.add_listener
def _require_scripted_demo(environment: Environment, **_: Any) -> None:
    # A real model would make every simulated turn a paid call.
    config = requests.get(f"{environment.host}/v1/config", timeout=10).json()
    if config != {"scripted_demo": True}:
        raise SystemExit("the API is not in scripted demo mode; refusing to run")


class Stages(LoadTestShape):
    """Users per stage, held for a fixed time each: LOAD_STAGES ("5,10,20,40,80") and
    LOAD_STAGE_SECONDS (180). One stage gives a constant load (game days)."""

    def __init__(self) -> None:
        super().__init__()
        self.stages = [int(n) for n in os.environ.get("LOAD_STAGES", "5,10,20,40,80").split(",")]
        self.seconds = float(os.environ.get("LOAD_STAGE_SECONDS", "180"))

    def tick(self) -> tuple[int, float] | None:
        index = int(self.get_run_time() // self.seconds)
        if index >= len(self.stages):
            return None
        return self.stages[index], 5.0


class Customer(HttpUser):
    wait_time = between(1, 3)

    def _record(self, name: str, started: float, error: str | None = None) -> None:
        self.environment.events.request.fire(
            request_type="TURN",
            name=name,
            response_time=(time.monotonic() - started) * 1000,
            response_length=0,
            exception=RuntimeError(error) if error else None,
            context={},
        )

    def _start(self, scenario: str) -> tuple[dict[str, str], str] | None:
        session = self.client.post("/v1/sessions/demo", json={"scenario": scenario})
        if session.status_code != 201:
            return None
        auth = {"Authorization": f"Bearer {session.json()['token']}"}
        thread = self.client.post("/v1/threads", json={}, headers=auth)
        if thread.status_code != 201:
            return None
        return auth, thread.json()["id"]

    @staticmethod
    def _events(response: requests.Response) -> Iterator[tuple[str, str, str]]:
        """(event id, event type, data) per Server-Sent Event."""
        event_id = event = ""
        data: list[str] = []
        for raw in response.iter_lines(decode_unicode=True):
            line = raw or ""
            if not line:
                if event:
                    yield event_id, event, "\n".join(data)
                event, data = "", []
            elif line.startswith("id: "):
                event_id = line[4:]
            elif line.startswith("event: "):
                event = line[7:]
            elif line.startswith("data: "):
                data.append(line[6:])

    def _turn(self, auth: dict[str, str], thread: str, content: str) -> str:
        """Sends one message and follows its turn to the end; returns the outcome."""
        started = time.monotonic()
        message_id = str(uuid.uuid4())
        headers = auth | {"Accept": "text/event-stream"}
        turn_id: str | None = None
        last_id: str | None = None
        seen_started = seen_text = False
        restarted = resumed = 0
        outcome = "incomplete"
        # Seconds from sending the message, for evals/load/report.py.
        timings: dict[str, float] = {}

        for _ in range(RETRY_ATTEMPTS):
            response = self.client.post(
                f"/v1/threads/{thread}/messages",
                json={"client_message_id": message_id, "content": content},
                headers=headers,
                stream=True,
                timeout=STREAM_TIMEOUT_SECONDS,
                name="/v1/threads/[id]/messages",
            )
            if response.status_code in (200, 201):
                break
            response.close()
            if response.status_code not in (409, 503):
                outcome = f"http_{response.status_code}"
                break
            time.sleep(float(response.headers.get("Retry-After", "1")))
        else:
            outcome = "retries_exhausted"
        if response.status_code not in (200, 201):
            self._record("turn: completed", started, outcome)
            _log({"kind": "turn", "thread": thread, "outcome": outcome})
            return outcome

        for attempt in range(RESUME_ATTEMPTS + 1):
            try:
                for event_id, event, data in self._events(response):
                    last_id = event_id or last_id
                    if event in ("turn.started", "turn.restarted"):
                        turn_id = turn_id or json.loads(data).get("turn_id")
                        if event == "turn.restarted":
                            restarted += 1
                        if not seen_started:
                            seen_started = True
                            timings["started"] = time.monotonic() - started
                            self._record("turn: started", started)
                    elif event == "reply.delta" and not seen_text:
                        seen_text = True
                        timings["first_text"] = time.monotonic() - started
                        self._record("turn: first reply text", started)
                    elif event == "turn.completed":
                        timings["completed"] = time.monotonic() - started
                        outcome = json.loads(data).get("status") or "completed"
                    elif event == "error":
                        outcome = "error_event"
                if outcome != "incomplete":
                    break
            except (requests.exceptions.RequestException, OSError):
                pass
            finally:
                response.close()
            # The stream ended before the turn did (a pod stopped): resume from the last
            # event, as the browser does.
            if attempt == RESUME_ATTEMPTS or turn_id is None:
                break
            resumed += 1
            time.sleep(0.5)
            response = self.client.get(
                f"/v1/threads/{thread}/turns/{turn_id}/events",
                headers=headers | ({"Last-Event-ID": last_id} if last_id else {}),
                stream=True,
                timeout=STREAM_TIMEOUT_SECONDS,
                name="/v1/threads/[id]/turns/[id]/events (resume)",
            )

        ok = outcome == "completed"
        self._record("turn: completed", started, None if ok else outcome)
        _log(
            {
                "kind": "turn",
                "thread": thread,
                "turn_id": turn_id,
                "outcome": outcome,
                "restarted": restarted,
                "resumed": resumed,
                **{f"{name}_s": round(value, 4) for name, value in timings.items()},
            }
        )
        return outcome

    def _await_booking(self, auth: dict[str, str], thread: str) -> None:
        started = time.monotonic()
        status, request_id = "unknown", None
        while time.monotonic() - started < BOOKING_TIMEOUT_SECONDS:
            listing = self.client.get(
                f"/v1/threads/{thread}/action-requests",
                headers=auth,
                name="/v1/threads/[id]/action-requests",
            )
            # Oldest first: the booking is the thread's latest request.
            items = listing.json()["items"] if listing.status_code == 200 else []
            if items:
                latest = items[-1]
                status, request_id = latest.get("status", "unknown"), latest.get("id")
                if status in FINAL:
                    break
            time.sleep(0.5)
        waited = time.monotonic() - started
        self._record("booking: executed", started, None if status == "executed" else status)
        _log(
            {
                "kind": "booking",
                "thread": thread,
                "request_id": request_id,
                "status": status,
                "executed_s": round(waited, 4),
            }
        )

    @task(3)
    def troubleshoot(self) -> None:
        scenario, first = random.choice(TROUBLESHOOTING)  # noqa: S311
        started = self._start(scenario)
        if started is None:
            return
        auth, thread = started
        for content in (first, "Is there an outage in my area?", "Why is my bill so high?"):
            if self._turn(auth, thread, content) != "completed":
                return
            time.sleep(THINK_SECONDS)

    @task(1)
    def book_visit(self) -> None:
        started = self._start("evening_disconnects")
        if started is None:
            return
        auth, thread = started
        for content in BOOKING:
            if self._turn(auth, thread, content) != "completed":
                return
            time.sleep(THINK_SECONDS)
        self._await_booking(auth, thread)
