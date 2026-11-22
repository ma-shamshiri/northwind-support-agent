"""Liveness for an orchestrator (Kubernetes): is every loop of the worker still turning?

The worker's loops catch their own errors and carry on, so a crash is not the failure
to detect: a step that never returns is (a hung connection, a deadlock). Each loop
beats after every step, failed or not; `GET /healthz` answers 503 once a loop has been
silent longer than its interval plus `STEP_ALLOWANCE_SECONDS`, and the orchestrator
restarts the process. Database or Redis being down is not a liveness failure: the
steps fail fast and the loops keep beating.

A plain asyncio server, not a web framework: one path, no request body, and the
worker has no other HTTP surface. Enabled only with `northwind-worker run
--health-port`, so local runs open no port.
"""

import asyncio
import json
import time
from collections.abc import Callable

# Longer than any step should take: a sweeper step may run a turn to its 60 s
# deadline and the retention step deletes in batches.
STEP_ALLOWANCE_SECONDS = 300.0
# A client that does not send its request line in this time is dropped.
READ_TIMEOUT_SECONDS = 5.0


class Heartbeats:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._limits: dict[str, float] = {}
        self._last: dict[str, float] = {}

    def register(self, name: str, interval_seconds: float) -> None:
        self._limits[name] = interval_seconds + STEP_ALLOWANCE_SECONDS
        self._last[name] = self._clock()

    def beat(self, name: str) -> None:
        self._last[name] = self._clock()

    def stalled(self) -> list[str]:
        now = self._clock()
        return sorted(n for n, limit in self._limits.items() if now - self._last[n] > limit)


def _response(status: str, body: dict[str, object]) -> bytes:
    payload = json.dumps(body).encode()
    head = (
        f"HTTP/1.1 {status}\r\nContent-Type: application/json\r\n"
        f"Content-Length: {len(payload)}\r\nConnection: close\r\n\r\n"
    )
    return head.encode() + payload


async def serve_health(heartbeats: Heartbeats, host: str, port: int) -> asyncio.Server:
    """Starts the server; the caller closes it. Port 0 picks a free port (tests)."""

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            line = await asyncio.wait_for(reader.readline(), READ_TIMEOUT_SECONDS)
            method, path, *_ = [*line.decode("latin-1").split(), "", ""]
            if method != "GET" or path != "/healthz":
                writer.write(_response("404 Not Found", {"error": "not_found"}))
            elif stalled := heartbeats.stalled():
                writer.write(_response("503 Service Unavailable", {"stalled": stalled}))
            else:
                writer.write(_response("200 OK", {"status": "ok"}))
            await writer.drain()
        except (TimeoutError, ConnectionError):
            pass
        finally:
            writer.close()

    return await asyncio.start_server(handle, host, port)
