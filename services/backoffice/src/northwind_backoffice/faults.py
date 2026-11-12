"""Fault injection for reliability tests (milestones 10 and 14).

Active only when BACKOFFICE_FAULT_INJECTION_ENABLED is true. Otherwise main.py mounts
neither the control routes nor the per-request hook, and the write path receives no
commit hook, so none of this code runs.

A rule targets a route name ("credits.issue"), a route group ("credits"), or every
agent route ("*"); admin and health routes are never targeted, so faults can always be
switched off again. Modes:

- latency: wait `latency_ms`, then handle the request normally.
- error: return `status_code` (default 503) without running the handler.
- hang: wait up to BACKOFFICE_FAULT_MAX_HANG_SECONDS, then 504; the client is expected
  to time out first.
- commit_then_fail: run and commit the write, then return the error instead of its
  response. This is what a lost response looks like to a client (a timeout, a reset
  connection, a 502 from a proxy) after the server did the work. Only a retry with the
  same Idempotency-Key reveals that the write happened. Applies to write routes only.

A rule fires either for the next `count` matching requests (deterministic control for
tests) or with probability `rate`. Rates are deterministic too: the n-th matching
request fires if hash(seed, n) < rate, with n from a shared counter, so a fixed seed
gives the same sequence of failures on every run and across replicas.

Rules and counters live in Redis, not in process memory: Kubernetes runs several
replicas (M12), and "fail the next request" must mean the next request to any of them.
They are disposable test configuration, which fits the rule that Redis holds nothing
irreplaceable. Each fault is logged at WARNING with the rule name, mode and route, so
game-day logs can tell injected faults from real ones; tokens and bodies are never
logged.
"""

import asyncio
import hashlib
import logging
import re
from enum import StrEnum
from typing import Annotated, Literal, Self

from fastapi import Depends, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator
from redis.asyncio import Redis

from northwind_backoffice.auth import agent_scope
from northwind_backoffice.errors import ApiError
from northwind_backoffice.state import get_state
from northwind_observability.metrics import faults_fired

logger = logging.getLogger(__name__)

_PREFIX = "backoffice:faults"
RULES_KEY = f"{_PREFIX}:rules"
NAME_PATTERN = r"^[a-z0-9][a-z0-9_-]{0,63}$"
_TARGET = re.compile(r"^(\*|[a-z_]+(\.[a-z_]+)?)$")


class FaultMode(StrEnum):
    LATENCY = "latency"
    ERROR = "error"
    HANG = "hang"
    COMMIT_THEN_FAIL = "commit_then_fail"


class FaultRule(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target: str = Field(description='Route name ("credits.issue"), group ("credits") or "*".')
    mode: FaultMode
    latency_ms: int | None = Field(default=None, ge=1, le=60_000)
    status_code: Literal[500, 502, 503, 504] = 503
    # For error and commit_then_fail: a Retry-After header in seconds, as a service
    # under load sends, to test that callers wait as told (milestone D).
    retry_after_seconds: int | None = Field(default=None, ge=0, le=600)
    rate: float | None = Field(default=None, gt=0, le=1)
    count: int | None = Field(default=None, ge=1)
    seed: int = 0

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if not _TARGET.fullmatch(self.target):
            raise ValueError('target must be a route name, a route group or "*"')
        if (self.rate is None) == (self.count is None):
            raise ValueError("set exactly one of rate or count")
        if (self.mode is FaultMode.LATENCY) != (self.latency_ms is not None):
            raise ValueError("latency_ms is required for latency mode and only allowed there")
        if self.retry_after_seconds is not None and self.mode not in (
            FaultMode.ERROR,
            FaultMode.COMMIT_THEN_FAIL,
        ):
            raise ValueError("retry_after_seconds applies to error and commit_then_fail modes")
        return self

    def matches(self, route_name: str) -> bool:
        return self.target in ("*", route_name, route_name.split(".", 1)[0])


class FaultRuleOut(FaultRule):
    name: str
    # For count rules: how many more matching requests will fire.
    remaining: int | None
    fired: int


def rate_fires(seed: int, n: int, rate: float) -> bool:
    """Whether the n-th matching request fires for a rate rule. Pure and
    deterministic: the same seed always gives the same sequence."""
    digest = hashlib.sha256(f"{seed}:{n}".encode()).digest()
    return int.from_bytes(digest[:8], "big") / 2**64 < rate


def _counter(kind: str, name: str) -> str:
    return f"{_PREFIX}:{kind}:{name}"


class FaultInjector:
    def __init__(self, redis: Redis, max_hang_seconds: float) -> None:
        self._redis = redis
        self._max_hang = max_hang_seconds

    # --- Control (admin routes) -----------------------------------------------------

    async def put_rule(self, name: str, rule: FaultRule) -> FaultRuleOut:
        """Creates or replaces a rule and resets its counters, atomically."""
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hset(RULES_KEY, name, rule.model_dump_json())
            pipe.delete(_counter("seen", name), _counter("fired", name))
            if rule.count is not None:
                pipe.set(_counter("remaining", name), rule.count)
            else:
                pipe.delete(_counter("remaining", name))
            await pipe.execute()
        return FaultRuleOut(**rule.model_dump(), name=name, remaining=rule.count, fired=0)

    async def list_rules(self) -> list[FaultRuleOut]:
        rules = await self._rules()
        out = []
        for name, rule in rules:
            remaining = await self._redis.get(_counter("remaining", name))
            fired = await self._redis.get(_counter("fired", name))
            out.append(
                FaultRuleOut(
                    **rule.model_dump(),
                    name=name,
                    remaining=max(int(remaining), 0) if remaining is not None else None,
                    fired=int(fired or 0),
                )
            )
        return out

    async def delete_rule(self, name: str) -> bool:
        async with self._redis.pipeline(transaction=True) as pipe:
            pipe.hdel(RULES_KEY, name)
            pipe.delete(*(_counter(kind, name) for kind in ("seen", "fired", "remaining")))
            removed, _ = await pipe.execute()
        return bool(removed)

    async def clear_rules(self) -> None:
        names = [name for name, _ in await self._rules()]
        keys = [_counter(kind, n) for n in names for kind in ("seen", "fired", "remaining")]
        await self._redis.delete(RULES_KEY, *keys)

    # --- Evaluation (request path) --------------------------------------------------

    async def before_handler(self, route_name: str) -> None:
        """Latency, error and hang rules, applied before the route runs."""
        for name, rule in await self._rules():
            if rule.mode is FaultMode.COMMIT_THEN_FAIL or not rule.matches(route_name):
                continue
            if not await self._fires(name, rule):
                continue
            logger.warning("injected fault rule=%s mode=%s route=%s", name, rule.mode, route_name)
            faults_fired.add(1, {"mode": rule.mode.value, "target": rule.target})
            if rule.mode is FaultMode.LATENCY:
                assert rule.latency_ms is not None  # noqa: S101 - guaranteed by the model
                await asyncio.sleep(rule.latency_ms / 1000)
            elif rule.mode is FaultMode.HANG:
                await asyncio.sleep(self._max_hang)
                raise _fault_error(504, name)
            else:
                raise _fault_error(rule.status_code, name, rule.retry_after_seconds)

    async def after_commit(self, route_name: str) -> None:
        """commit_then_fail rules, applied after a write has committed."""
        for name, rule in await self._rules():
            if rule.mode is not FaultMode.COMMIT_THEN_FAIL or not rule.matches(route_name):
                continue
            if await self._fires(name, rule):
                logger.warning(
                    "injected fault rule=%s mode=%s route=%s", name, rule.mode, route_name
                )
                faults_fired.add(1, {"mode": rule.mode.value, "target": rule.target})
                raise _fault_error(rule.status_code, name, rule.retry_after_seconds)

    async def _rules(self) -> list[tuple[str, FaultRule]]:
        raw = await self._redis.hgetall(RULES_KEY)
        rules = [
            (key.decode() if isinstance(key, bytes) else key, FaultRule.model_validate_json(value))
            for key, value in raw.items()
        ]
        return sorted(rules)  # by name: the same order on every replica

    async def _fires(self, name: str, rule: FaultRule) -> bool:
        if rule.count is not None:
            # DECR is atomic across replicas: exactly `count` requests see a value >= 0.
            fires = int(await self._redis.decr(_counter("remaining", name))) >= 0
        else:
            assert rule.rate is not None  # noqa: S101 - guaranteed by the model
            n = int(await self._redis.incr(_counter("seen", name)))
            fires = rate_fires(rule.seed, n, rule.rate)
        if fires:
            await self._redis.incr(_counter("fired", name))
        return fires


def _fault_error(status_code: int, rule_name: str, retry_after: int | None = None) -> ApiError:
    headers = {"Retry-After": str(retry_after)} if retry_after is not None else None
    return ApiError(
        status_code, "fault_injected", f"Injected fault (rule {rule_name}).", headers=headers
    )


async def inject_before_handler(request: Request, _: Annotated[None, Depends(agent_scope)]) -> None:
    """Router dependency, mounted only when fault injection is enabled. It depends on
    the agent scope check, so unauthenticated requests never consume a rule."""
    faults = get_state(request).faults
    route = request.scope.get("route")
    if faults is not None and route is not None:
        await faults.before_handler(route.name)
