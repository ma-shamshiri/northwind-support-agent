"""Every metric the services record, defined once so names and labels stay consistent.

Instruments use the OpenTelemetry API only. Created at import, they record into the
process's meter provider once a service configures one (telemetry.py), and do nothing
before. The collector exposes them to Prometheus with unit and type suffixes:
`agent.turn.duration` (unit s) becomes `agent_turn_duration_seconds`, a counter
`agent.turns` becomes `agent_turns_total`.

Labels never carry IDs (turns, threads, accounts): each distinct label value is a new
time series, and IDs would make them unbounded.
"""

from typing import Literal

from opentelemetry import metrics

_meter = metrics.get_meter("northwind")

# Every fallback and degraded mode, in one counter, so one dashboard panel and one
# alert cover all of them. A fallback that is not counted can hide a regression for
# days: the stream reader once fell back to Postgres on every read and nothing noticed.
DegradedMode = Literal[
    "model_fallback",
    "retrieval_keyword",
    "stream_postgres_fallback",
    "backoffice_unavailable",
    "thread_events_unavailable",
    "rate_limit_store_unavailable",
]

degraded_events = _meter.create_counter(
    "degraded.events",
    unit="{event}",
    description="Fallbacks and degraded modes taken, by mode",
)


def record_degraded(mode: DegradedMode) -> None:
    degraded_events.add(1, {"mode": mode})


# --- Agent turns (API) ---------------------------------------------------------------

turns = _meter.create_counter(
    "agent.turns", unit="{turn}", description="Finished turns, by trigger and outcome"
)
turn_duration = _meter.create_histogram(
    "agent.turn.duration",
    unit="s",
    description="From the start of a turn's attempt to its stored outcome",
    explicit_bucket_boundaries_advisory=[0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30, 45, 60],
)
time_to_first_token = _meter.create_histogram(
    "agent.time_to_first_token",
    unit="s",
    description="From the start of a turn's attempt to its first reply text",
    explicit_bucket_boundaries_advisory=[0.25, 0.5, 1, 1.5, 2, 3, 4, 5, 7.5, 10, 15, 20, 30],
)

# --- Model and tool calls (agent_core) ------------------------------------------------

model_calls = _meter.create_counter(
    "agent.model.calls", unit="{call}", description="Model calls, by provider, model, outcome"
)
model_call_duration = _meter.create_histogram(
    "agent.model.call.duration",
    unit="s",
    description="Duration of one streamed model call",
    explicit_bucket_boundaries_advisory=[0.25, 0.5, 1, 2, 3, 5, 7.5, 10, 15, 20, 30],
)
model_tokens = _meter.create_counter(
    "agent.model.tokens",
    unit="{token}",
    description="Tokens by provider, model and type (input, cached_input, output, embedding)",
)
# No unit: "USD" is not a UCUM unit, and the name already says what is counted.
model_cost = _meter.create_counter(
    "agent.model.cost_usd", unit="", description="Expected cost of model calls in USD"
)
tool_calls = _meter.create_counter(
    "agent.tool.calls", unit="{call}", description="Tool calls, by tool and result status"
)
tool_duration = _meter.create_histogram(
    "agent.tool.duration",
    unit="s",
    description="Duration of one tool call",
    explicit_bucket_boundaries_advisory=[0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10],
)

# --- Backoffice (its own process) -----------------------------------------------------

faults_fired = _meter.create_counter(
    "backoffice.faults.fired", unit="{fault}", description="Injected faults, by mode and target"
)
