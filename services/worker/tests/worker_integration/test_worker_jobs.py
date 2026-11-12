"""Periodic jobs run in one worker at a time."""

import asyncio

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from northwind_worker.jobs import with_lock

pytestmark = pytest.mark.integration


async def test_a_job_runs_in_one_worker_at_a_time(
    sessions: async_sessionmaker[AsyncSession],
) -> None:
    started = asyncio.Event()
    release = asyncio.Event()
    runs: list[str] = []

    async def slow() -> None:
        runs.append("first")
        started.set()
        await release.wait()

    async def quick() -> None:
        runs.append("second")

    first = asyncio.create_task(with_lock(sessions, "retention", slow))
    await started.wait()
    # Another worker, while the first still holds the job's lock: skips it.
    assert await with_lock(sessions, "retention", quick) is False
    # A different job is not blocked.
    assert await with_lock(sessions, "sweep_turns", quick) is True
    release.set()
    assert await first is True
    # Once the first has finished, the job can run again.
    assert await with_lock(sessions, "retention", quick) is True
    assert runs == ["first", "second", "second"]
