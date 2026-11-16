"""The API, as the voice worker uses it: with the call's grant, on the call's thread.

The worker is a client of the API like the browser, with a narrower credential (ADR
0009): it posts what the customer said as a message, reads the turn's event stream,
reports what was played of each reply, and ends the call.
"""

import json
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any

import httpx


@dataclass(frozen=True)
class TurnEvent:
    type: str
    data: dict[str, Any]


class ApiError(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(f"API answered {status}")
        self.status = status


class VoiceApi:
    def __init__(self, client: httpx.AsyncClient, grant: str, thread_id: str) -> None:
        self._client = client
        self._auth = {"Authorization": f"Bearer {grant}"}
        self._thread = thread_id

    async def turn(self, transcript: str) -> AsyncIterator[TurnEvent]:
        """Posts the customer's words and yields the turn's events (turn_events.py)."""
        body = {"client_message_id": str(uuid.uuid4()), "content": transcript}
        async with self._client.stream(
            "POST",
            f"/v1/threads/{self._thread}/messages",
            json=body,
            headers=self._auth | {"Accept": "text/event-stream"},
            timeout=httpx.Timeout(10.0, read=90.0),
        ) as response:
            if response.status_code >= 400:
                raise ApiError(response.status_code)
            async for event in _events(response.aiter_lines()):
                yield event

    async def report_spoken(self, message_id: str, spoken: str, *, interrupted: bool) -> None:
        response = await self._client.post(
            f"/v1/threads/{self._thread}/messages/{message_id}/spoken",
            json={"spoken": spoken, "interrupted": interrupted},
            headers=self._auth,
        )
        if response.status_code >= 400:
            raise ApiError(response.status_code)

    async def end_call(self) -> None:
        await self._client.delete(f"/v1/threads/{self._thread}/voice-grant", headers=self._auth)


async def _events(lines: AsyncIterator[str]) -> AsyncIterator[TurnEvent]:
    """Server-Sent Events: `event:` and `data:` lines, dispatched on a blank line;
    comments (keep-alive pings) and IDs are ignored."""
    kind, data = "message", ""
    async for line in lines:
        if not line:
            if data:
                yield TurnEvent(kind, json.loads(data))
            kind, data = "message", ""
        elif line.startswith("event:"):
            kind = line.removeprefix("event:").strip()
        elif line.startswith("data:"):
            data += line.removeprefix("data:").strip()
    if data:
        yield TurnEvent(kind, json.loads(data))
