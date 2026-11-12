"""Worker settings: the API's (same `.env`, same database, Redis and backoffice), plus
the worker's own `WORKER_*` timings."""

from pydantic import Field

from northwind_api.config import Settings


class WorkerSettings(Settings):
    # Streams are named <prefix>:<topic>, the dead-letter stream <prefix>:dead.
    worker_stream_prefix: str = "jobs"
    # Seconds between outbox polls: the longest an event waits before it is published.
    worker_relay_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    # An event published this long ago that no consumer has finished is published again:
    # Redis may have lost it.
    worker_republish_after_seconds: float = Field(default=300.0, ge=10)
    # A delivered entry unacknowledged this long is claimed by another consumer: the one
    # that had it crashed or hangs.
    worker_claim_idle_seconds: float = Field(default=60.0, ge=1)
    # Deliveries after which an event goes to the dead-letter stream instead.
    worker_max_deliveries: int = Field(default=5, ge=1, le=100)
