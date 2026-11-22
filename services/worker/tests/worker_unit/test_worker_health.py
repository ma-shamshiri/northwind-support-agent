"""The worker's liveness endpoint: 200 while every loop beats, 503 naming the loop once
one has been silent past its interval plus the allowance. No database or Redis."""

from collections.abc import AsyncIterator

import httpx
import pytest

from northwind_worker.health import STEP_ALLOWANCE_SECONDS, Heartbeats, serve_health


class Clock:
    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock() -> Clock:
    return Clock()


@pytest.fixture
def heartbeats(clock: Clock) -> Heartbeats:
    beats = Heartbeats(clock)
    beats.register("publish_pending", 1.0)
    beats.register("retention", 3600.0)
    return beats


@pytest.fixture
async def base_url(heartbeats: Heartbeats) -> AsyncIterator[str]:
    server = await serve_health(heartbeats, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.close()
        await server.wait_closed()


def test_a_loop_stalls_only_after_its_interval_plus_the_allowance(
    heartbeats: Heartbeats, clock: Clock
) -> None:
    clock.now += 1.0 + STEP_ALLOWANCE_SECONDS
    assert heartbeats.stalled() == []
    clock.now += 0.1
    assert heartbeats.stalled() == ["publish_pending"]
    heartbeats.beat("publish_pending")
    assert heartbeats.stalled() == []


def test_a_slow_job_has_its_own_longer_limit(heartbeats: Heartbeats, clock: Clock) -> None:
    clock.now += 3600.0
    heartbeats.beat("publish_pending")
    assert heartbeats.stalled() == []
    clock.now += STEP_ALLOWANCE_SECONDS + 0.1
    heartbeats.beat("publish_pending")
    assert heartbeats.stalled() == ["retention"]


async def test_healthz_reports_ok_then_the_stalled_loop(
    base_url: str, heartbeats: Heartbeats, clock: Clock
) -> None:
    async with httpx.AsyncClient(base_url=base_url) as client:
        ok = await client.get("/healthz")
        assert (ok.status_code, ok.json()) == (200, {"status": "ok"})

        clock.now += 2.0 + STEP_ALLOWANCE_SECONDS
        stalled = await client.get("/healthz")
        assert (stalled.status_code, stalled.json()) == (503, {"stalled": ["publish_pending"]})


async def test_other_paths_and_methods_are_not_found(base_url: str) -> None:
    async with httpx.AsyncClient(base_url=base_url) as client:
        assert (await client.get("/")).status_code == 404
        assert (await client.post("/healthz")).status_code == 404
