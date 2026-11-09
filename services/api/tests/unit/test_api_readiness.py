import asyncio

from northwind_api.readiness import run_checks


async def _ok() -> None:
    return None


async def _fails() -> None:
    raise ConnectionError("refused")


async def _hangs() -> None:
    await asyncio.sleep(60)


async def test_all_checks_pass() -> None:
    assert await run_checks({"a": _ok, "b": _ok}, timeout_seconds=1) == {"a": True, "b": True}


async def test_failing_check_is_reported_and_others_still_run() -> None:
    assert await run_checks({"a": _fails, "b": _ok}, timeout_seconds=1) == {"a": False, "b": True}


async def test_hanging_check_is_bounded_by_timeout() -> None:
    async with asyncio.timeout(2):  # the test itself must not hang if bounding breaks
        result = await run_checks({"slow": _hangs}, timeout_seconds=0.05)
    assert result == {"slow": False}
