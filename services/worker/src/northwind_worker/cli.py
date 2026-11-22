"""Worker command line.

    uv run northwind-worker run [--health-port 8002]

runs the outbox relay, the stream consumers and the periodic jobs until SIGTERM or
SIGINT. Reads the API's `.env` (DATABASE_URL, REDIS_URL, ...) and WORKER_* settings.
"""

import argparse
import asyncio
import signal
import sys

from pydantic import ValidationError

from northwind_worker.config import WorkerSettings
from northwind_worker.main import run


async def _run(settings: WorkerSettings, health_port: int | None) -> None:
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for signum in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(signum, stop.set)
    await run(settings, stop, health_port)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="northwind-worker", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)
    run_cmd = commands.add_parser("run", help="run the worker until stopped")
    run_cmd.add_argument(
        "--health-port",
        type=int,
        default=None,
        help="serve GET /healthz (liveness) on this port; off by default",
    )
    args = parser.parse_args(argv)
    try:
        settings = WorkerSettings()
    except ValidationError as exc:
        sys.stderr.write(f"Invalid configuration:\n{exc}\n")
        return 2
    asyncio.run(_run(settings, args.health_port))
    return 0
