"""Customer notifications: an action request was approved, rejected, expired or ran.

The message itself is already in the conversation (the API writes it with the change).
This handler does what the API cannot do inside its transaction: tell the customer
outside the chat (a simulated email: the delivery row is the record), and announce
`messages.changed` to clients that have the conversation open, so they reload it.
"""

import logging
import uuid

from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from northwind_api.models import NotificationDelivery
from northwind_api.turn_events import TurnEventBuffer
from northwind_worker.consumer import Event

logger = logging.getLogger(__name__)


class NotificationHandler:
    def __init__(self, buffer: TurnEventBuffer) -> None:
        self._buffer = buffer

    async def __call__(self, db: AsyncSession, event: Event) -> None:
        thread_id = uuid.UUID(event.payload["thread_id"])
        request_id = uuid.UUID(event.payload["action_request_id"])
        # Unique per event: a second delivery of the same event sends nothing.
        await db.execute(
            insert(NotificationDelivery)
            .values(
                event_id=event.id,
                thread_id=thread_id,
                action_request_id=request_id,
                status=event.payload["status"],
            )
            .on_conflict_do_nothing(index_elements=["event_id"])
        )
        await self._buffer.publish_thread(thread_id, "messages.changed")
        logger.info("notified the customer of request %s (%s)", request_id, event.payload["status"])
