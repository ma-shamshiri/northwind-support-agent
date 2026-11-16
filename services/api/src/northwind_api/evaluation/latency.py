"""Where the time before a turn's first reply text goes, from its trace (milestone E).

Input is a trace as Tempo returns it (OTLP JSON, `batches` or `resourceSpans`). The
breakdown covers the interval from the API receiving the message to the first reply
text, which is what the customer waits for:

- before the turn: the request's own work before the `agent.turn` span starts
  (session check, storing the message);
- model calls that started before the first text, each split into waiting for the
  first chunk (which includes any reasoning) and generating after it; for the call
  that carries the reply, only up to `reply_started`;
- tool calls before the first text, with retrieval and the query embedding inside;
- the rest: our own code between those (graph nodes, the policy gate, database work).

Pure functions over parsed spans: `evals/latency/breakdown.py` fetches and writes.
"""

import math
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Span:
    name: str
    span_id: str
    parent_id: str
    start_ns: int
    end_ns: int
    attributes: Mapping[str, Any]
    events: Mapping[str, int] = field(default_factory=dict)  # first time of each name

    @property
    def seconds(self) -> float:
        return (self.end_ns - self.start_ns) / 1e9


def _value(raw: Mapping[str, Any]) -> Any:
    if "stringValue" in raw:
        return raw["stringValue"]
    if "intValue" in raw:
        return int(raw["intValue"])  # OTLP JSON encodes 64-bit integers as strings
    if "doubleValue" in raw:
        return float(raw["doubleValue"])
    if "boolValue" in raw:
        return bool(raw["boolValue"])
    if "arrayValue" in raw:
        return tuple(_value(v) for v in raw["arrayValue"].get("values", []))
    return None


def parse_trace(document: Mapping[str, Any]) -> list[Span]:
    """Spans of one trace from Tempo's JSON (v1 `batches` or v2 `trace.resourceSpans`)."""
    resources = document.get("batches") or document.get("trace", {}).get("resourceSpans")
    if resources is None:
        resources = document.get("resourceSpans", [])
    spans: list[Span] = []
    for resource in resources:
        scopes = resource.get("scopeSpans") or resource.get("instrumentationLibrarySpans") or []
        for scope in scopes:
            for raw in scope.get("spans", []):
                events: dict[str, int] = {}
                for event in raw.get("events", []):
                    events.setdefault(event["name"], int(event["timeUnixNano"]))
                spans.append(
                    Span(
                        name=raw["name"],
                        span_id=raw.get("spanId", ""),
                        parent_id=raw.get("parentSpanId", ""),
                        start_ns=int(raw["startTimeUnixNano"]),
                        end_ns=int(raw["endTimeUnixNano"]),
                        attributes={
                            a["key"]: _value(a["value"]) for a in raw.get("attributes", [])
                        },
                        events=events,
                    )
                )
    return spans


@dataclass(frozen=True)
class ModelCall:
    number: int
    seconds: float
    to_first_chunk: float | None
    to_reply: float | None  # only for the call that started the reply
    input_tokens: int
    cached_input_tokens: int
    output_tokens: int
    reasoning_tokens: int
    tool_calls: tuple[str, ...]


@dataclass(frozen=True)
class TurnBreakdown:
    turn_id: str
    first_text: float | None  # seconds from the request to the first reply text
    before_turn: float
    model_waiting: float  # model time before the first chunk, summed over calls
    model_generating: float  # model time after the first chunk, up to the first text
    tools: float
    retrieval: float
    embeddings: float
    other: float
    calls_before_text: int
    calls: tuple[ModelCall, ...]


def _overlap(span: Span, until_ns: int) -> float:
    return max(0, min(span.end_ns, until_ns) - span.start_ns) / 1e9


def breakdown(turn_id: str, spans: Sequence[Span]) -> TurnBreakdown:
    turns = sorted(
        (
            s
            for s in spans
            if s.name == "agent.turn" and s.attributes.get("northwind.turn.id") == turn_id
        ),
        key=lambda s: s.start_ns,
    )
    if not turns:
        raise ValueError(f"no agent.turn span for turn {turn_id}")
    turn = turns[0]  # a takeover adds attempts; the first is what the customer waited on
    by_id = {s.span_id: s for s in spans}
    request = by_id.get(turn.parent_id)
    origin = request.start_ns if request is not None else turn.start_ns
    first_ms = turn.attributes.get("northwind.turn.time_to_first_text_ms")
    end = turn.start_ns + int(first_ms) * 1_000_000 if first_ms is not None else turn.end_ns

    chats = sorted((s for s in spans if s.name.startswith("chat ")), key=lambda s: s.start_ns)
    before = [c for c in chats if c.start_ns < end]
    waiting = generating = 0.0
    calls: list[ModelCall] = []
    for number, chat in enumerate(chats, start=1):
        # `first_chunk` in the first baseline (any stream event), `first_output` since.
        first_chunk = chat.events.get("first_output", chat.events.get("first_chunk"))
        reply = chat.events.get("reply_started")
        if chat in before:
            stop = min(chat.end_ns, end)
            chunk_at = min(first_chunk, stop) if first_chunk is not None else stop
            waiting += (chunk_at - chat.start_ns) / 1e9
            generating += (stop - chunk_at) / 1e9
        attributes = chat.attributes
        calls.append(
            ModelCall(
                number=number,
                seconds=chat.seconds,
                to_first_chunk=(first_chunk - chat.start_ns) / 1e9 if first_chunk else None,
                to_reply=(reply - chat.start_ns) / 1e9 if reply else None,
                input_tokens=int(attributes.get("gen_ai.usage.input_tokens", 0)),
                cached_input_tokens=int(attributes.get("gen_ai.usage.cache_read.input_tokens", 0)),
                output_tokens=int(attributes.get("gen_ai.usage.output_tokens", 0)),
                reasoning_tokens=int(attributes.get("gen_ai.usage.reasoning.output_tokens", 0)),
                tool_calls=tuple(attributes.get("northwind.response.tool_calls", ())),
            )
        )

    def total(prefix: str) -> float:
        return sum(
            _overlap(s, end) for s in spans if s.name.startswith(prefix) and s.start_ns < end
        )

    tools = total("execute_tool ")
    first_text = (end - origin) / 1e9 if first_ms is not None else None
    elapsed = (end - origin) / 1e9
    before_turn = (turn.start_ns - origin) / 1e9
    return TurnBreakdown(
        turn_id=turn_id,
        first_text=first_text,
        before_turn=before_turn,
        model_waiting=waiting,
        model_generating=generating,
        tools=tools,
        retrieval=total("retrieval"),
        embeddings=total("embeddings"),
        other=max(0.0, elapsed - before_turn - waiting - generating - tools),
        calls_before_text=len(before),
        calls=tuple(calls),
    )


def percentile(values: Sequence[float], share: float) -> float:
    """Nearest-rank percentile, as in the SLO measurement."""
    ordered = sorted(values)
    return ordered[max(0, math.ceil(share * len(ordered)) - 1)]


_COMPONENTS = (
    ("first_text", "Server time to first reply text"),
    ("before_turn", "Request before the turn"),
    ("model_waiting", "Model: waiting for the first chunk"),
    ("model_generating", "Model: generating after the first chunk"),
    ("tools", "Tool calls"),
    ("retrieval", "of which retrieval"),
    ("embeddings", "of which the query embedding"),
    ("other", "Our own code between them"),
)


def render(rows: Iterable[TurnBreakdown]) -> str:
    """A Markdown summary: medians and p95 per component, then the model calls."""
    turns = list(rows)
    lines = [
        "| Component | p50 (s) | p95 (s) | Mean share of first text |",
        "|---|---|---|---|",
    ]
    timed = [t for t in turns if t.first_text is not None]
    for key, label in _COMPONENTS:
        values = [float(getattr(t, key)) for t in timed]
        if not values:
            continue
        shares = [float(getattr(t, key)) / t.first_text for t in timed if t.first_text]
        p50, p95 = percentile(values, 0.5), percentile(values, 0.95)
        share = sum(shares) / len(timed)
        lines.append(f"| {label} | {p50:.2f} | {p95:.2f} | {share:.0%} |")
    calls = [c for t in turns for c in t.calls]
    before = [t.calls_before_text for t in turns]
    notes = [f"Turns: {len(turns)}; with reply text: {len(timed)}."]
    if before:
        notes.append(
            f"Model calls started before the first text: mean {sum(before) / len(before):.2f},"
            f" max {max(before)}; model calls in total: {len(calls)}."
        )
    chunked = [c.to_first_chunk for c in calls if c.to_first_chunk is not None]
    if chunked:
        durations = [c.seconds for c in calls]
        notes.append(
            f"Per call: duration p50 {percentile(durations, 0.5):.2f} s"
            f" (p95 {percentile(durations, 0.95):.2f} s); time to first chunk p50"
            f" {percentile(chunked, 0.5):.2f} s (p95 {percentile(chunked, 0.95):.2f} s)."
        )
    input_tokens = sum(c.input_tokens for c in calls)
    if input_tokens:
        cached = sum(c.cached_input_tokens for c in calls)
        notes.append(
            f"Per call: input tokens mean {input_tokens / len(calls):.0f}"
            f" ({cached / input_tokens:.0%} cached), output mean"
            f" {sum(c.output_tokens for c in calls) / len(calls):.0f}, of which reasoning mean"
            f" {sum(c.reasoning_tokens for c in calls) / len(calls):.0f}."
        )
    if calls:
        steps: dict[str, int] = {}
        for call in calls:
            for name in call.tool_calls or ("(no tool call)",):
                steps[name] = steps.get(name, 0) + 1
        ordered = sorted(steps.items(), key=lambda item: -item[1])
        notes.append("Steps chosen: " + ", ".join(f"{n} {c}" for n, c in ordered) + ".")
    return "\n".join(lines) + "\n\n" + "\n".join(notes) + "\n"
