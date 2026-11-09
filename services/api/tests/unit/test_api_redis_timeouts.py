"""The Redis client must outlast the event readers' blocking reads."""

from northwind_api.main import REDIS_SOCKET_TIMEOUT_SECONDS
from northwind_api.turn_events import DEFAULT_TIMINGS


def test_blocking_reads_end_before_the_socket_timeout() -> None:
    # A blocking XREAD waits up to ping_seconds for an event. With a shorter socket
    # timeout, redis-py raises TimeoutError while the read is still legitimately
    # waiting, and the readers give up on the buffer.
    assert DEFAULT_TIMINGS.ping_seconds * 1.5 < REDIS_SOCKET_TIMEOUT_SECONDS
