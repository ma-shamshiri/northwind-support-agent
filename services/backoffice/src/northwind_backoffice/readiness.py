"""Readiness checks: can this instance serve traffic right now?

The runner repeats the API's (northwind_api.readiness); see errors.py on duplication.
"""

import asyncio
import logging
from collections.abc import Awaitable, Callable, Mapping

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

logger = logging.getLogger(__name__)

Check = Callable[[], Awaitable[None]]


def postgres_check(engine: AsyncEngine) -> Check:
    async def check() -> None:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))

    return check


def redis_check(redis: Redis) -> Check:
    async def check() -> None:
        await redis.ping()

    return check


async def run_checks(checks: Mapping[str, Check], timeout_seconds: float) -> dict[str, bool]:
    """Runs all checks concurrently, each bounded by the timeout; True means healthy."""

    async def run_one(name: str, check: Check) -> bool:
        try:
            async with asyncio.timeout(timeout_seconds):
                await check()
        except Exception as exc:  # any failure, including timeout, means not ready
            # Type and message only: driver messages name host and port, not passwords.
            logger.warning("readiness check %s failed: %s: %s", name, type(exc).__name__, exc)
            return False
        return True

    results = await asyncio.gather(*(run_one(name, check) for name, check in checks.items()))
    return dict(zip(checks, results, strict=True))
