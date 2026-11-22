"""Every metric the services record, defined once so names and labels stay consistent.

Instruments use the OpenTelemetry API only. Created at import, they record into the
process's meter provider once a service configures one (telemetry.py), and do nothing
before. The collector exposes them to Prometheus with unit and type suffixes:
`agent.turn.duration` (unit s) becomes `agent_turn_duration_seconds`, a counter
`agent.turns` becomes `agent_turns_total`.

Labels never carry IDs (turns, threads, accounts): each distinct label value is a new
time series, and IDs would make them unbounded.
"""

from collections.abc import AsyncGenerator, AsyncIterator, Callable, Iterable
from typing import Literal

from opentelemetry import metrics
from opentelemetry.metrics import CallbackOptions, Observation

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


# --- Open event streams (API) ---------------------------------------------------------

# A stream holds a connection and a reader for as long as it is open, mostly waiting:
# CPU says little about how loaded an API process is, and this says it directly. The
# cloud plan scales the API on it (ADR 0010).
StreamKind = Literal["turn", "thread"]

open_streams = _meter.create_up_down_counter(
    "api.streams.open",
    unit="{stream}",
    description="Server-Sent Event streams open now, by kind",
)


async def count_open_stream[T](kind: StreamKind, stream: AsyncIterator[T]) -> AsyncGenerator[T]:
    """Yields what `stream` yields, counted as open from the first item to the end,
    however it ends (finished, failed, or the client went away)."""
    open_streams.add(1, {"kind": kind})
    try:
        async for item in stream:
            yield item
    finally:
        open_streams.add(-1, {"kind": kind})


# --- Agent turns (API) ---------------------------------------------------------------

turns = _meter.create_counter(
    "agent.turns",
    unit="{turn}",
    # Outcomes: completed; failed (the apology: something broke); refused (a token
    # budget or the kill switch stopped it); lease_lost and cancelled (an attempt that
    # another attempt continues); error (the outcome could not be stored).
    description="Finished turn attempts, by trigger and outcome",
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
    # 12 s is the SLO threshold (deploy/observability/rules/slo.yml): the alert counts
    # the turns in that bucket, so it must be a boundary. 52 s was the first threshold
    # (milestone D) and stays a boundary, so older data reads the same.
    explicit_bucket_boundaries_advisory=[
        0.25,
        0.5,
        1,
        1.5,
        2,
        3,
        4,
        5,
        7.5,
        10,
        12,
        15,
        20,
        25,
        30,
        40,
        45,
        52,
        60,
    ],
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

# --- Dependencies: retries and circuit breakers (agent_core.resilience) ---------------

dependency_retries = _meter.create_counter(
    "dependency.retries",
    unit="{retry}",
    description="Retries of calls to a dependency, by dependency and reason",
)
circuit_breaker_transitions = _meter.create_counter(
    "circuit_breaker.transitions",
    unit="{transition}",
    description="Breaker state changes, by dependency and new state",
)
circuit_breaker_rejections = _meter.create_counter(
    "circuit_breaker.rejections",
    unit="{call}",
    description="Calls refused at once because the dependency's breaker was open",
)


# Observable gauges are registered with a callback by the module that owns the state.
BREAKER_STATE = "circuit_breaker.state"


def observe_breaker_states(
    callback: Callable[[CallbackOptions], Iterable[Observation]],
) -> None:
    """Registers the gauge of breaker states (0 closed, 1 half-open, 2 open)."""
    _meter.create_observable_gauge(
        BREAKER_STATE,
        callbacks=[callback],
        # No unit: "1" would become a "_ratio" suffix in Prometheus.
        unit="",
        description="Breaker state per dependency: 0 closed, 1 half-open, 2 open",
    )


# --- Rate limits and spending (API, northwind_api.limits) ------------------------------

rate_limit_rejections = _meter.create_counter(
    "rate_limit.rejections",
    unit="{request}",
    description="Requests or model calls refused by a rate limit or token budget, by limit",
)
kill_switch_rejections = _meter.create_counter(
    "kill_switch.rejections",
    unit="{call}",
    description="Model calls refused by the spending kill switch, by reason",
)
SPEND_TODAY = "agent.spend_today_usd"
SPEND_LIMIT = "agent.spend_limit_usd"


def observe_spend(
    today: Callable[[CallbackOptions], Iterable[Observation]],
    limit: Callable[[CallbackOptions], Iterable[Observation]],
) -> None:
    """Registers the gauges of today's spending (as this process last read it) and the
    daily limit, both in USD, so alerts can compare them."""
    _meter.create_observable_gauge(
        SPEND_TODAY, callbacks=[today], unit="", description="Spending today (UTC) in USD"
    )
    _meter.create_observable_gauge(
        SPEND_LIMIT, callbacks=[limit], unit="", description="Daily spending limit in USD"
    )


# --- Worker (services/worker) -----------------------------------------------------------

worker_events = _meter.create_counter(
    "worker.events",
    unit="{event}",
    description="Events handled, by topic and outcome (processed, duplicate, failed, dead)",
)
cleanup_deleted = _meter.create_counter(
    "cleanup.deleted",
    unit="{row}",
    description="Rows and records removed by the worker's jobs, by job and kind",
)
ACTION_REQUESTS_PENDING = "action_requests.pending"
OUTBOX_UNPUBLISHED = "outbox.unpublished"
# Seconds in the name, no unit: an observable gauge would otherwise get two suffixes.
OUTBOX_OLDEST_AGE = "outbox.oldest_unpublished_age_seconds"
STREAM_PENDING = "stream.pending"


def observe_worker(
    unpublished: Callable[[CallbackOptions], Iterable[Observation]],
    oldest_age: Callable[[CallbackOptions], Iterable[Observation]],
    pending: Callable[[CallbackOptions], Iterable[Observation]],
    requests: Callable[[CallbackOptions], Iterable[Observation]],
) -> None:
    """Registers the worker's queue gauges, read from values its sampler keeps."""
    _meter.create_observable_gauge(
        OUTBOX_UNPUBLISHED,
        callbacks=[unpublished],
        unit="{event}",
        description="Outbox events not yet published",
    )
    _meter.create_observable_gauge(
        OUTBOX_OLDEST_AGE,
        callbacks=[oldest_age],
        unit="",
        description="Age of the oldest unpublished outbox event",
    )
    _meter.create_observable_gauge(
        STREAM_PENDING,
        callbacks=[pending],
        unit="{entry}",
        description="Stream entries delivered and not yet acknowledged, by topic",
    )
    _meter.create_observable_gauge(
        ACTION_REQUESTS_PENDING,
        callbacks=[requests],
        unit="{request}",
        description="Action requests waiting for the customer or an operator, by status",
    )


# --- Backoffice (its own process) -----------------------------------------------------

faults_fired = _meter.create_counter(
    "backoffice.faults.fired", unit="{fault}", description="Injected faults, by mode and target"
)


# Every observable gauge, for the dashboard consistency test.
OBSERVABLE_GAUGES = (
    BREAKER_STATE,
    "agent.spend_today_usd",
    "agent.spend_limit_usd",
    OUTBOX_UNPUBLISHED,
    OUTBOX_OLDEST_AGE,
    STREAM_PENDING,
    ACTION_REQUESTS_PENDING,
)
