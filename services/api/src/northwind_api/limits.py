"""Rate limits, token budgets and the daily spending kill switch, kept in Redis.

**Rate limits** are token buckets: a bucket holds up to `burst` tokens and refills at a
steady rate; each request takes one, and an empty bucket answers 429 with Retry-After
(the seconds until the next token). One Lua script reads, refills and takes atomically,
with Redis's own clock, so every API replica shares the same buckets.

- Demo sessions per client IP: each one provisions a backoffice sandbox.
- Messages per session: faster than anyone types, slower than a script.

**Token budgets** cap what one person can make the model read and write: per session,
and per client IP per UTC day (so opening more sessions does not reset it). They are
checked before a turn starts (429) and before every model call, and charged after it.

**Kill switch.** Every model call adds its cost to today's total (UTC); once it reaches
SPEND_DAILY_LIMIT_USD, or an operator has paused spending (`northwind-api spending`),
no model call is made. It **fails closed**: if Redis cannot be read, the call is
refused, because a counter we cannot read cannot protect the budget. The limit can be
overshot by the calls already in flight when it is reached (at most the number of
running turns times one call's output cap).

Rate limits and token budgets **fail open**: with Redis down they let requests through,
counted as `degraded.events` (mode `rate_limit_store_unavailable`) and alerted. Cost
stays bounded because the kill switch, failing closed, stops every model call then.
"""

import logging
import math
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import TYPE_CHECKING

from redis.asyncio import Redis
from redis.exceptions import RedisError

from agent_core.context import ModelCallRefusedError
from northwind_api.errors import ApiError
from northwind_observability import metrics
from northwind_observability.metrics import record_degraded

if TYPE_CHECKING:
    from fastapi import Request

    from northwind_api.config import Settings

logger = logging.getLogger(__name__)

# Returns {allowed (0/1), seconds until a token is available}. KEYS[1]: the bucket.
# ARGV: burst, refill per second.
_BUCKET_SCRIPT = """
local burst = tonumber(ARGV[1])
local rate = tonumber(ARGV[2])
local clock = redis.call('TIME')
local now = tonumber(clock[1]) + tonumber(clock[2]) / 1000000
local state = redis.call('HMGET', KEYS[1], 'tokens', 'at')
local tokens = tonumber(state[1]) or burst
local at = tonumber(state[2]) or now
tokens = math.min(burst, tokens + (now - at) * rate)
local allowed = 0
local wait = 0
if tokens >= 1 then
  tokens = tokens - 1
  allowed = 1
else
  wait = (1 - tokens) / rate
end
redis.call('HSET', KEYS[1], 'tokens', tokens, 'at', now)
redis.call('EXPIRE', KEYS[1], math.ceil(burst / rate) + 60)
return {allowed, tostring(wait)}
"""

MICRO = 1_000_000


class RateLimitedError(Exception):
    def __init__(self, limit: str, retry_after: int) -> None:
        super().__init__(limit)
        self.limit = limit
        self.retry_after = retry_after


@dataclass(frozen=True)
class Bucket:
    name: str
    burst: int
    per_second: float


@dataclass(frozen=True)
class LimitSettings:
    demo_sessions: Bucket
    messages: Bucket
    session_tokens: int
    ip_tokens_per_day: int
    daily_spend_usd: float
    # Keys start with this, so tests (and a second deployment on one Redis) are apart.
    prefix: str = "limits"
    # False: no rate limits or token budgets (the evaluation harness, most tests). The
    # kill switch always applies.
    enabled: bool = True


def _day() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%d")


class Limits:
    def __init__(self, redis: Redis, settings: LimitSettings) -> None:
        self._redis = redis
        self._settings = settings
        self._bucket = redis.register_script(_BUCKET_SCRIPT)
        self.last_spend_usd = 0.0

    def _key(self, *parts: str) -> str:
        return ":".join((self._settings.prefix, *parts))

    # --- Rate limits ------------------------------------------------------------------

    async def demo_session(self, client_ip: str) -> None:
        await self._take(self._settings.demo_sessions, client_ip)

    async def message(self, session_id: uuid.UUID) -> None:
        await self._take(self._settings.messages, str(session_id))

    async def _take(self, bucket: Bucket, subject: str) -> None:
        if not self._settings.enabled:
            return
        key = self._key("bucket", bucket.name, subject)
        try:
            allowed, wait = await self._bucket(keys=[key], args=[bucket.burst, bucket.per_second])
        except RedisError:
            logger.warning("rate limit %s: store unavailable, request let through", bucket.name)
            record_degraded("rate_limit_store_unavailable")
            return
        if not int(allowed):
            metrics.rate_limit_rejections.add(1, {"limit": bucket.name})
            raise RateLimitedError(bucket.name, max(1, math.ceil(float(wait))))

    # --- Token budgets ----------------------------------------------------------------

    async def check_tokens(self, session_id: uuid.UUID | None, client_ip: str | None) -> None:
        """Raises ModelCallRefusedError("token_budget") if a budget is used up."""
        if not self._settings.enabled:
            return
        keys, caps = self._budget_keys(session_id, client_ip)
        if not keys:
            return
        try:
            used = await self._redis.mget(keys)
        except RedisError:
            logger.warning("token budgets: store unavailable, call let through")
            record_degraded("rate_limit_store_unavailable")
            return
        for value, cap, key in zip(used, caps, keys, strict=True):
            if int(value or 0) >= cap:
                limit = "session_tokens" if ":session:" in key else "ip_tokens_per_day"
                metrics.rate_limit_rejections.add(1, {"limit": limit})
                raise ModelCallRefusedError("token_budget")

    async def charge_tokens(
        self, session_id: uuid.UUID | None, client_ip: str | None, tokens: int
    ) -> None:
        if not self._settings.enabled or tokens <= 0:
            return
        keys, _ = self._budget_keys(session_id, client_ip)
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                for key in keys:
                    pipe.incrby(key, tokens)
                    # Outlives a demo session (2 hours) and the UTC day.
                    pipe.expire(key, 2 * 86_400)
                await pipe.execute()
        except RedisError:
            logger.warning("token budgets: could not charge %s tokens", tokens)
            record_degraded("rate_limit_store_unavailable")

    def _budget_keys(
        self, session_id: uuid.UUID | None, client_ip: str | None
    ) -> tuple[list[str], list[int]]:
        keys: list[str] = []
        caps: list[int] = []
        if session_id is not None:
            keys.append(self._key("tokens", "session", str(session_id)))
            caps.append(self._settings.session_tokens)
        if client_ip is not None:
            keys.append(self._key("tokens", "ip", client_ip, _day()))
            caps.append(self._settings.ip_tokens_per_day)
        return keys, caps

    # --- Kill switch ------------------------------------------------------------------

    async def check_spending(self) -> None:
        """Raises ModelCallRefusedError("spending_paused") unless a model call may be
        made. Fails closed: an unreadable counter refuses the call."""
        try:
            paused, spent = await self._redis.mget(
                [self._key("spend", "paused"), self._key("spend", _day())]
            )
        except RedisError:
            logger.error("kill switch: spending counter unavailable, model call refused")
            metrics.kill_switch_rejections.add(1, {"reason": "counter_unavailable"})
            raise ModelCallRefusedError("spending_paused") from None
        self.last_spend_usd = int(spent or 0) / MICRO
        if paused:
            metrics.kill_switch_rejections.add(1, {"reason": "manual"})
            raise ModelCallRefusedError("spending_paused")
        if self.last_spend_usd >= self._settings.daily_spend_usd:
            metrics.kill_switch_rejections.add(1, {"reason": "limit"})
            raise ModelCallRefusedError("spending_paused")

    async def charge_spending(self, cost_usd: float) -> None:
        micro = math.ceil(cost_usd * MICRO)
        if micro <= 0:
            return
        key = self._key("spend", _day())
        try:
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.incrby(key, micro)
                pipe.expire(key, 3 * 86_400)
                total, _ = await pipe.execute()
            self.last_spend_usd = int(total) / MICRO
        except RedisError:
            # The next check reads the counter and refuses if it is still unavailable.
            logger.error("kill switch: could not add $%.6f to today's spending", cost_usd)

    async def pause(self) -> None:
        await self._redis.set(self._key("spend", "paused"), "1")

    async def resume(self) -> None:
        await self._redis.delete(self._key("spend", "paused"))

    async def status(self) -> tuple[bool, float, float]:
        """(paused, spent today in USD, the daily limit)."""
        paused, spent = await self._redis.mget(
            [self._key("spend", "paused"), self._key("spend", _day())]
        )
        return bool(paused), int(spent or 0) / MICRO, self._settings.daily_spend_usd


@dataclass
class TurnBudget:
    """The agent's ModelBudget for one turn: who it charges, and the shared limits."""

    limits: Limits
    session_id: uuid.UUID | None = None
    client_ip: str | None = None

    async def before_call(self) -> None:
        await self.limits.check_spending()
        await self.limits.check_tokens(self.session_id, self.client_ip)

    async def after_call(self, tokens: int, cost_usd: float) -> None:
        await self.limits.charge_spending(cost_usd)
        await self.limits.charge_tokens(self.session_id, self.client_ip, tokens)


def limit_settings(settings: "Settings") -> LimitSettings:
    return LimitSettings(
        demo_sessions=Bucket(
            "demo_sessions",
            settings.rate_limit_demo_sessions_burst,
            settings.rate_limit_demo_sessions_per_hour / 3600,
        ),
        messages=Bucket(
            "messages",
            settings.rate_limit_messages_burst,
            settings.rate_limit_messages_per_minute / 60,
        ),
        session_tokens=settings.token_budget_per_session,
        ip_tokens_per_day=settings.token_budget_per_ip_per_day,
        daily_spend_usd=settings.spend_daily_limit_usd,
        prefix=settings.limits_key_prefix,
        enabled=settings.rate_limits_enabled,
    )


def client_ip(request: "Request") -> str:
    """The client's address as uvicorn reports it. Behind a proxy this is the proxy,
    unless uvicorn trusts its forwarding headers (--forwarded-allow-ips, milestone F)."""
    return request.client.host if request.client is not None else "unknown"


def rate_limited(exc: RateLimitedError) -> ApiError:
    return ApiError(
        429,
        "rate_limited",
        "Too many requests. Please wait a moment and try again.",
        headers={"Retry-After": str(exc.retry_after)},
    )


def refused(exc: ModelCallRefusedError) -> ApiError:
    if exc.reason == "token_budget":
        return ApiError(
            429,
            "token_budget_exhausted",
            "This demo session has used its share of the assistant. Please try again tomorrow.",
        )
    return ApiError(
        503, "spending_paused", "The assistant is paused right now. Please try again later."
    )
