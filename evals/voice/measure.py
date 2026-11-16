"""Voice latency measurement (decision 45, ADR 0009): a scripted customer on a real call.

    uv run python evals/voice/measure.py --worker-log <file> --out results/voice-latency/<name>

PAID: the agent's model, speech-to-text and text-to-speech. Needs the API (real model),
the voice worker (its log going to --worker-log), the LiveKit server and the backoffice.

The customer is a LiveKit participant that plays the fixed utterances
(evals/voice/utterances/, made by make_utterances.py) in real time, with silence in
between, and listens for the agent's audio. Per turn it records, on its own clock, the
time from the end of its speech to the agent's first audio. The worker logs LiveKit's
per-stage timings for each turn (end of turn, transcription, the agent's first text,
text-to-speech first audio, end to end), which are joined by turn order. After the
script, it talks over the agent's reply once, to record an interruption.

Writes `turns.jsonl` (timings only, no text) and `summary.md`.
"""

import argparse
import asyncio
import json
import math
import time
from array import array
from pathlib import Path
from typing import Any

import httpx
from livekit import rtc

HERE = Path(__file__).parent
RATE = 24_000  # the utterances' sample rate
FRAME = RATE // 100  # 10 ms
# The agent is speaking when its audio is louder than this (16-bit RMS); it has
# finished when it stays below it this long.
SPEAKING_RMS = 300.0
QUIET_SECONDS = 2.0
TURN_TIMEOUT = 60.0
METRICS_PREFIX = "voice turn metrics"
BUDGET = {  # decision 45 (ADR 0009), p50 allowances in seconds
    "end_of_turn_delay": 0.6,
    "transcription_delay": 0.8,
    "llm_node_ttft": 4.2,
    "tts_node_ttfb": 0.7,
    "e2e_latency": 6.7,
}


def _rms(frame: rtc.AudioFrame) -> float:
    samples = array("h", bytes(frame.data))
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


class Customer:
    def __init__(self) -> None:
        self.room = rtc.Room()
        self.source = rtc.AudioSource(RATE, 1)
        self.agent_loud_at: float | None = None  # last time the agent was audible
        self.first_audio_after: dict[float, float] = {}
        self._speaking_until = 0.0
        self._waiting_since: float | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def _keep(self, task: asyncio.Task[None]) -> None:
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)

    async def join(self, url: str, token: str) -> None:
        self.room.on("track_subscribed", self._subscribed)
        await self.room.connect(url, token)
        track = rtc.LocalAudioTrack.create_audio_track("microphone", self.source)
        options = rtc.TrackPublishOptions(source=rtc.TrackSource.SOURCE_MICROPHONE)
        await self.room.local_participant.publish_track(track, options)
        self._keep(asyncio.create_task(self._silence()))

    def _subscribed(self, track: rtc.Track, *_: Any) -> None:
        if track.kind == rtc.TrackKind.KIND_AUDIO:
            self._keep(asyncio.create_task(self._listen(track)))

    async def _listen(self, track: rtc.Track) -> None:
        async for event in rtc.AudioStream(track, sample_rate=RATE, num_channels=1):
            if _rms(event.frame) >= SPEAKING_RMS:
                now = time.monotonic()
                self.agent_loud_at = now
                if self._waiting_since is not None:
                    self.first_audio_after[self._waiting_since] = now
                    self._waiting_since = None

    async def _silence(self) -> None:
        """Silence whenever the customer is not speaking: VAD needs to hear it."""
        quiet = rtc.AudioFrame(bytes(FRAME * 2), RATE, 1, FRAME)
        while True:
            if time.monotonic() >= self._speaking_until:
                await self.source.capture_frame(quiet)
            else:
                await asyncio.sleep(0.01)

    async def say(self, pcm: bytes) -> float:
        """Plays the utterance in real time; returns when its last frame was sent."""
        self._speaking_until = time.monotonic() + len(pcm) / (RATE * 2) + 1.0
        for start in range(0, len(pcm) - FRAME * 2 + 1, FRAME * 2):
            await self.source.capture_frame(
                rtc.AudioFrame(pcm[start : start + FRAME * 2], RATE, 1, FRAME)
            )
        ended = time.monotonic()
        self._speaking_until = ended
        self._waiting_since = ended
        return ended

    async def until_quiet(self, since: float) -> bool:
        """Waits for the agent's reply to start and finish; False on a timeout."""
        deadline = since + TURN_TIMEOUT
        while time.monotonic() < deadline:
            loud = self.agent_loud_at
            if loud is not None and loud > since and time.monotonic() - loud >= QUIET_SECONDS:
                return True
            await asyncio.sleep(0.05)
        return False


async def run(api: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    script = json.loads((HERE / "utterances.json").read_text())
    async with httpx.AsyncClient(base_url=api, timeout=30) as client:
        created = await client.post("/v1/sessions/demo", json={"scenario": script["scenario"]})
        created.raise_for_status()
        auth = {"Authorization": f"Bearer {created.json()['token']}"}
        thread = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
        call = (await client.post(f"/v1/threads/{thread}/voice-calls", headers=auth)).json()
        customer = Customer()
        await customer.join(call["url"], call["token"])
        await customer.until_quiet(time.monotonic())  # the greeting
        rows: list[dict[str, Any]] = []
        for number, _ in enumerate(script["turns"]):
            pcm = (HERE / "utterances" / f"{number}.pcm").read_bytes()
            ended = await customer.say(pcm)
            answered = await customer.until_quiet(ended)
            first = customer.first_audio_after.get(ended)
            rows.append(
                {
                    "turn": number,
                    "answered": answered,
                    "client_first_audio_seconds": round(first - ended, 3) if first else None,
                    "started_utc": time.strftime("%H:%M:%S", time.gmtime()),
                }
            )
            print(json.dumps(rows[-1]))  # noqa: T201 - progress of a manual run
        # An interruption: ask something long, then talk over the answer.
        long = (HERE / "utterances" / "0.pcm").read_bytes()
        ended = await customer.say(long)
        while customer.first_audio_after.get(ended) is None and time.monotonic() - ended < 30:  # noqa: ASYNC110 - polls a dict set by the listener
            await asyncio.sleep(0.05)
        await asyncio.sleep(1.5)  # let it speak a little
        interruption = (HERE / "utterances" / f"{len(script['turns'])}.pcm").read_bytes()
        await customer.say(interruption)
        await customer.until_quiet(time.monotonic())
        await customer.room.disconnect()
        messages = (await client.get(f"/v1/threads/{thread}/messages", headers=auth)).json()
    spoken = [
        {
            "channel": m.get("channel"),
            "interrupted": m.get("interrupted"),
            "reported": m.get("spoken_content") is not None,
            "kind": m.get("kind"),
        }
        for m in messages["items"]
        if m["role"] == "assistant"
    ]
    return rows, {"thread_id": thread, "replies": spoken}


def stages(worker_log: Path, since: str) -> list[dict[str, float]]:
    """LiveKit's per-turn timings from the worker's log, assistant items in order."""
    found: list[dict[str, float]] = []
    seen: set[tuple[str, str]] = set()
    for line in worker_log.read_text().splitlines():
        if METRICS_PREFIX not in line:
            continue
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        # Our formatter writes `time`, LiveKit's own `timestamp`: a line may be in both.
        stamp = str(record.get("time") or record.get("timestamp") or "")
        message = str(record.get("message", ""))
        if stamp < since or (stamp[:22], message) in seen:
            continue
        seen.add((stamp[:22], message))
        found.append(json.loads(message.split(METRICS_PREFIX, 1)[1]))
    # A turn's timings are split over its user item (end of turn, transcription) and
    # its assistant item (first text, first audio, end to end): pair them in order.
    turns: list[dict[str, float]] = []
    current: dict[str, float] = {}
    for item in found:
        current |= {k: v for k, v in item.items() if k != "role"}
        if item.get("role") == "assistant":
            turns.append(current)
            current = {}
    return turns


def _percentile(values: list[float], share: float) -> float:
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


def write(
    out: Path, rows: list[dict[str, Any]], timings: list[dict[str, float]], record: dict[str, Any]
) -> None:
    for row, timing in zip(rows, timings[1:], strict=False):  # timings[0]: the greeting
        row["stages"] = {k: round(v, 3) for k, v in timing.items() if k in BUDGET}
    with (out / "turns.jsonl").open("w") as file:
        for row in rows:
            file.write(json.dumps(row) + "\n")
    (out / "call.json").write_text(json.dumps(record, indent=1) + "\n")
    lines = [
        "# Voice latency (one call, real model and speech)",
        "",
        f"Turns: {len(rows)}; answered: {sum(r['answered'] for r in rows)}.",
        "",
        "| Stage | Budget p50 (s) | Measured p50 (s) | p95 (s) | n |",
        "|---|---|---|---|---|",
    ]
    for stage, allowance in BUDGET.items():
        values = [r["stages"][stage] for r in rows if stage in r.get("stages", {})]
        if values:
            lines.append(
                f"| {stage} | {allowance} | {_percentile(values, 0.5):.2f} |"
                f" {_percentile(values, 0.95):.2f} | {len(values)} |"
            )
    client = [r["client_first_audio_seconds"] for r in rows if r["client_first_audio_seconds"]]
    if client:
        lines.append(
            f"| first audio, customer's clock | 3.1 (any) / 6.7 (answer) |"
            f" {_percentile(client, 0.5):.2f} | {_percentile(client, 0.95):.2f} | {len(client)} |"
        )
    interrupted = [r for r in record["replies"] if r["interrupted"]]
    lines += ["", f"Replies talked over: {len(interrupted)} (expected 1, the last)."]
    (out / "summary.md").write_text("\n".join(lines) + "\n")
    print((out / "summary.md").read_text())  # noqa: T201 - result of a manual run


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--api", default="http://127.0.0.1:8000")
    parser.add_argument("--worker-log", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=False)
    since = time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime())
    rows, record = asyncio.run(run(args.api))
    write(args.out, rows, stages(args.worker_log, since), record)


if __name__ == "__main__":
    main()
