"""The transactional outbox: events for the worker, written with the change they report.

`add` only stages the row in the caller's transaction; nothing is sent here. If the
transaction commits, the worker publishes the event (services/worker); if it rolls back,
the event never existed. Without this, a change could commit while its notification is
lost (a crash between the commit and a publish to Redis), or a notification could go
out for a change that then rolled back.
"""

from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import ActionStatus, OutboxEvent
from northwind_observability.telemetry import current_carrier

# Topics, one Redis stream each (jobs:<topic>).
CUSTOMER_NOTIFICATION = "customer.notification"

# Statuses a customer hears about outside the conversation: decisions made without
# them, or long after they last looked.
NOTIFIED = frozenset(
    {
        ActionStatus.APPROVED,
        ActionStatus.REJECTED,
        ActionStatus.EXPIRED,
        ActionStatus.EXECUTED,
        ActionStatus.FAILED,
    }
)


def add(db: AsyncSession, topic: str, payload: dict[str, Any]) -> None:
    """Stages an event in `db`'s transaction. Payloads carry IDs and codes only."""
    db.add(OutboxEvent(topic=topic, payload=payload, trace_context=current_carrier() or None))
