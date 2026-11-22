"""The open-streams gauge: up while a stream is being read, down however it ends."""

from collections.abc import AsyncIterator

import pytest

from northwind_observability.metrics import count_open_stream
from northwind_observability.testing import Metrics

NAME = "api.streams.open"


async def _events(fail_after: int | None = None) -> AsyncIterator[str]:
    for n in range(3):
        if fail_after is not None and n == fail_after:
            raise RuntimeError("the reader failed")
        yield f"event {n}"


async def test_counted_while_open_and_released_at_the_end(metrics: Metrics) -> None:
    before = metrics.value(NAME, kind="turn")
    stream = count_open_stream("turn", _events())
    assert await anext(stream) == "event 0"
    assert metrics.value(NAME, kind="turn") == before + 1
    assert [item async for item in stream] == ["event 1", "event 2"]
    assert metrics.value(NAME, kind="turn") == before


async def test_released_when_the_reader_fails(metrics: Metrics) -> None:
    before = metrics.value(NAME, kind="thread")
    with pytest.raises(RuntimeError):
        _ = [item async for item in count_open_stream("thread", _events(fail_after=1))]
    assert metrics.value(NAME, kind="thread") == before


async def test_released_when_the_client_goes_away(metrics: Metrics) -> None:
    # A disconnect closes the response's generator while it waits between events.
    before = metrics.value(NAME, kind="thread")
    stream = count_open_stream("thread", _events())
    await anext(stream)
    await stream.aclose()
    assert metrics.value(NAME, kind="thread") == before
