"""Deadlines, retries and circuit breakers for the agent's dependencies.

**Deadline.** A turn has 60 seconds. Each call it makes (model, backoffice, embeddings)
gets the smaller of its own timeout and the time the turn has left, minus a margin
for storing the outcome, so no call can outlive its turn. The deadline is held in a
context variable set by the turn (`deadline_after`); asyncio copies it into every task
the turn starts, including LangGraph's node tasks, so nothing has to pass it along.

**Retries** make a transient failure invisible to the customer, but every retry is
extra load on a dependency that may be failing because of load. Three rules keep
retries from making an outage worse:

- Only transient failures are retried (timeouts, connection errors, 502/503/504, and
  429 when the server says when to come back), and only operations that are safe to
  repeat: reads, and writes with an idempotency key (ADR 0002). A 4xx business
  rejection is an answer, never retried: the backoffice stores no result for it, so a
  retry would be evaluated again and might succeed later.
- One layer retries, never two: the backoffice client here, with the SDKs' own retries
  switched off. Two layers of three attempts would make nine.
- Backoff is exponential with full jitter (a random wait between 0 and the cap), so
  clients that failed together do not retry together; a `Retry-After` from the server
  replaces it. No retry starts if it could not finish within the deadline.

**Circuit breaker.** After 5 consecutive transient failures, calls to a dependency fail
at once for 30 seconds instead of waiting for timeouts: the dependency gets room to
recover, and customers get an honest answer quickly. Then one probe call is let
through (half-open); its success closes the breaker, its failure opens it again. State
is per process. The thresholds are configured defaults, to be revisited with the load
test in milestone F, not measurements.
"""

import asyncio
import contextlib
import random
import time
from collections.abc import AsyncIterator, Iterator
from contextvars import ContextVar
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from enum import IntEnum
from typing import Literal

from opentelemetry.metrics import CallbackOptions, Observation

from northwind_observability import metrics

# Time kept back from every call for what follows it: storing the reply, the apology.
DEADLINE_MARGIN_SECONDS = 1.0

_deadline: ContextVar[float | None] = ContextVar("turn_deadline", default=None)


class DeadlineExceededError(TimeoutError):
    """The turn has no time left for another call: a timeout of the turn, handled
    like one."""


@contextlib.contextmanager
def deadline_after(seconds: float) -> Iterator[None]:
    """Calls made inside (and in tasks started inside) must end within `seconds`."""
    token = _deadline.set(time.monotonic() + seconds)
    try:
        yield
    finally:
        _deadline.reset(token)


@contextlib.asynccontextmanager
async def turn_deadline(seconds: float) -> AsyncIterator[None]:
    """A turn's time limit: the deadline for the calls inside, and a timeout that
    stops the turn itself (TimeoutError) if it runs past it."""
    with deadline_after(seconds):
        async with asyncio.timeout(seconds):
            yield


def remaining() -> float | None:
    """Seconds left before the current deadline, or None without one."""
    deadline = _deadline.get()
    return None if deadline is None else deadline - time.monotonic()


def call_timeout(configured: float) -> float:
    """The timeout for one call: its own, or less if the turn has less time left."""
    left = remaining()
    if left is None:
        return configured
    available = left - DEADLINE_MARGIN_SECONDS
    if available <= 0:
        raise DeadlineExceededError
    return min(configured, available)


# --- Retries -------------------------------------------------------------------------

RetryReason = Literal["timeout", "connect", "5xx", "retry_after"]


@dataclass(frozen=True)
class RetryPolicy:
    max_attempts: int = 3
    base_seconds: float = 0.2
    cap_seconds: float = 2.0
    # A Retry-After longer than this is not waited for: the call fails instead.
    max_retry_after_seconds: float = 10.0

    def delay(self, attempt: int, retry_after: float | None) -> float | None:
        """Seconds to wait before attempt `attempt + 1` (attempts count from 1), or
        None if no further attempt may start."""
        if attempt >= self.max_attempts:
            return None
        if retry_after is not None:
            if retry_after > self.max_retry_after_seconds:
                return None
            wait = retry_after
        else:
            # Full jitter: uniform between 0 and the exponential cap. Not for security.
            wait = random.uniform(0, min(self.cap_seconds, self.base_seconds * 2 ** (attempt - 1)))  # noqa: S311
        left = remaining()
        if left is not None and wait >= left - DEADLINE_MARGIN_SECONDS:
            return None
        return wait


NO_RETRIES = RetryPolicy(max_attempts=1)


def parse_retry_after(value: str | None) -> float | None:
    """Seconds from a Retry-After header (delta seconds or an HTTP date), or None."""
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        moment = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, moment.timestamp() - time.time())


def record_retry(dependency: str, reason: RetryReason) -> None:
    metrics.dependency_retries.add(1, {"dependency": dependency, "reason": reason})


# --- Circuit breaker -----------------------------------------------------------------


class BreakerState(IntEnum):
    CLOSED = 0
    HALF_OPEN = 1
    OPEN = 2


class CircuitOpenError(Exception):
    """The dependency's breaker is open: the call was not made."""


class CircuitBreaker:
    """Per-process breaker for one dependency. Only transient failures count."""

    def __init__(
        self, dependency: str, *, failure_threshold: int = 5, open_seconds: float = 30.0
    ) -> None:
        self.dependency = dependency
        self._threshold = failure_threshold
        self._open_seconds = open_seconds
        self._state = BreakerState.CLOSED
        self._failures = 0
        self._opened_at = 0.0
        self._probing = False
        _BREAKERS[dependency] = self

    @property
    def state(self) -> BreakerState:
        if self._state is BreakerState.OPEN and self._cooled_down():
            return BreakerState.HALF_OPEN
        return self._state

    def before_call(self) -> None:
        """Raises CircuitOpenError unless a call may go ahead."""
        if self._state is BreakerState.CLOSED:
            return
        if self._state is BreakerState.OPEN and self._cooled_down():
            self._move(BreakerState.HALF_OPEN)
        if self._state is BreakerState.HALF_OPEN and not self._probing:
            # One probe at a time; everyone else fails fast until it reports back.
            self._probing = True
            return
        metrics.circuit_breaker_rejections.add(1, {"dependency": self.dependency})
        raise CircuitOpenError(self.dependency)

    def record_success(self) -> None:
        self._failures = 0
        self._probing = False
        if self._state is not BreakerState.CLOSED:
            self._move(BreakerState.CLOSED)

    def record_failure(self) -> None:
        self._probing = False
        self._failures += 1
        if self._state is BreakerState.HALF_OPEN or (
            self._state is BreakerState.CLOSED and self._failures >= self._threshold
        ):
            self._opened_at = time.monotonic()
            self._move(BreakerState.OPEN)

    def release_probe(self) -> None:
        """The probe call ended without telling us anything (cancelled)."""
        self._probing = False

    def _cooled_down(self) -> bool:
        return time.monotonic() - self._opened_at >= self._open_seconds

    def _move(self, state: BreakerState) -> None:
        self._state = state
        metrics.circuit_breaker_transitions.add(
            1, {"dependency": self.dependency, "state": state.name.lower()}
        )


# The latest breaker per dependency, reported by the state gauge.
_BREAKERS: dict[str, CircuitBreaker] = {}


def _observe_breakers(options: CallbackOptions) -> list[Observation]:
    return [
        Observation(int(breaker.state), {"dependency": name}) for name, breaker in _BREAKERS.items()
    ]


metrics.observe_breaker_states(_observe_breakers)
