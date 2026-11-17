"""From what the customer said to what the agent says (ADR 0009).

`TurnBridge.speak` takes one final transcript and yields the text to speak, as it
arrives: LiveKit's text-to-speech starts on the first complete sentence. It yields:

- an acknowledgement while tools run ("One moment, checking your connection history."),
  built only from the API's customer-safe activity labels, once per label, and only if
  no reply text has arrived `ack_delay` seconds after the customer finished;
- the reply text as the API streams it;
- at the end, whatever the stored reply adds to the streamed draft (code writes the
  read-back of a proposal after the model's text, so it never streams).

`SpokenReporter` then tells the API what the customer heard: LiveKit's record of what
played, minus the acknowledgements. Anything that cannot be matched to the stored reply
is not reported, and an unreported reply counts as not heard.
"""

import asyncio
import contextlib
import logging
import time
from collections import deque
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass, field
from typing import Any

from northwind_voice.api import ApiError, TurnEvent, VoiceApi

logger = logging.getLogger(__name__)

APOLOGY = "Sorry, I couldn't get an answer just now. Please try again in a moment."
SLOW_DOWN = "Sorry, that was a lot at once. Please wait a moment, then say that again."
RESTART = "Sorry, let me start that again. "
_DONE = object()


class Flush:
    """Speak what was yielded so far now: an acknowledgement is a sentence of its own,
    and LiveKit's sentence tokenizer would otherwise hold it for the next one."""


FLUSH = Flush()


def acknowledgement(label: str) -> str:
    return f"One moment, {label[:1].lower()}{label[1:]}. "


@dataclass
class SpokenTurn:
    """What one turn yielded, to match against what LiveKit reports as played."""

    reply_id: str | None = None
    reply: str = ""  # the stored reply, when the yielded text ends with all of it
    before: list[str] = field(default_factory=list)  # yielded before the reply text
    reported: bool = False


class TurnBridge:
    def __init__(
        self,
        api: VoiceApi,
        *,
        ack_delay: float = 1.0,
        previous_wait: float = 60.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._api = api
        self._ack_delay = ack_delay
        self._clock = clock
        self._previous_wait = previous_wait
        # Recent turns, oldest first: LiveKit reports what played of a reply after the
        # customer's next words may already have started the next turn (barge-in).
        self.recent: deque[SpokenTurn] = deque(maxlen=8)
        # The API turn of the previous call, while it still runs. LiveKit abandons a
        # reply when the customer goes on speaking (one sentence committed as a turn,
        # the next one arriving after), but the API turn keeps running and holds the
        # thread: posting the next words now would get 409 `turn_in_progress`.
        self._previous: asyncio.Task[None] | None = None

    async def speak(self, transcript: str) -> AsyncIterator[str | Flush]:
        turn = SpokenTurn()
        self.recent.append(turn)
        started = self._clock()
        await self._previous_finished()
        queue: asyncio.Queue[Any] = asyncio.Queue()
        reader = asyncio.create_task(self._read(transcript, queue))
        self._previous = reader
        streamed = ""
        label: str | None = None
        acked: set[str] = set()
        while True:
            waiting = label is not None and label not in acked and not streamed
            timeout = max(0.0, started + self._ack_delay - self._clock()) if waiting else None
            try:
                item = await asyncio.wait_for(queue.get(), timeout)
            except TimeoutError:
                assert label is not None  # noqa: S101 - only waiting with a label
                acked.add(label)
                turn.before.append(acknowledgement(label))
                yield turn.before[-1]
                yield FLUSH
                continue
            if item is _DONE:
                return
            if isinstance(item, BaseException):
                said = SLOW_DOWN if isinstance(item, ApiError) and item.status == 429 else APOLOGY
                turn.before.append(said)
                yield said
                return
            event: TurnEvent = item
            if event.type == "tool.activity" and not streamed:
                label = str(event.data.get("label") or "") or None
            elif event.type == "reply.delta":
                text = str(event.data.get("text", ""))
                streamed += text
                yield text
            elif event.type == "turn.restarted" and streamed:
                # Said cannot be unsaid: correct it out loud, then the new reply.
                turn.before += [streamed, RESTART]
                streamed = ""
                yield RESTART
                yield FLUSH
            elif event.type == "turn.completed":
                tail = self._finish(turn, event, streamed)
                if tail:
                    yield tail
            elif event.type == "error":
                turn.before.append(streamed + APOLOGY)
                yield APOLOGY

    async def _previous_finished(self) -> None:
        previous = self._previous
        if previous is None or previous.done():
            return
        try:
            await asyncio.wait_for(asyncio.shield(previous), self._previous_wait)
        except TimeoutError:
            previous.cancel()  # then this turn gets 409, spoken as an apology
            with contextlib.suppress(asyncio.CancelledError):
                await previous

    def _finish(self, turn: SpokenTurn, event: TurnEvent, streamed: str) -> str:
        replies = event.data.get("replies") or []
        if not replies:
            return ""
        reply = replies[-1]
        content = str(reply.get("content", ""))
        turn.reply_id = str(reply.get("id")) if reply.get("id") else None
        if content.startswith(streamed):
            turn.reply = content
            return content[len(streamed) :]
        # The stored reply is not the draft (a rewritten reply): say it in full; what
        # played no longer matches it, so it is not reported and counts as not heard.
        turn.reply_id = None
        return f" {content}"

    async def _read(self, transcript: str, queue: asyncio.Queue[Any]) -> None:
        try:
            async for event in self._api.turn(transcript):
                await queue.put(event)
        except Exception as exc:  # any failure is spoken as an apology, never silence
            logger.warning("voice turn failed: %s", type(exc).__name__)
            await queue.put(exc)
        await queue.put(_DONE)


class SpokenReporter:
    """Reports what LiveKit says played of a reply (`conversation_item_added`).

    The item is matched to the oldest completed turn not yet reported whose text it
    fits; each turn is reported once. A reply abandoned before its API turn completed
    has no reply ID and is never matched: unreported, it counts as not heard.
    """

    def __init__(self, api: VoiceApi, bridge: TurnBridge) -> None:
        self._api = api
        self._bridge = bridge

    def heard(self, played: str, *, interrupted: bool) -> tuple[SpokenTurn, str] | None:
        """(the turn, the part of its reply the customer heard), or None if unknown."""
        played = " ".join(played.split())
        for turn in self._bridge.recent:
            if turn.reported or turn.reply_id is None:
                continue
            spoken_prefix = " ".join("".join(turn.before).split())
            if not played.startswith(spoken_prefix):
                continue
            heard = played[len(spoken_prefix) :].strip()
            reply = " ".join(turn.reply.split())
            if reply.startswith(heard) and (interrupted or heard == reply):
                return turn, heard
        return None

    async def report(self, played: str, *, interrupted: bool) -> None:
        found = self.heard(played, interrupted=interrupted)
        if found is None:
            logger.info("played text not matched to a stored reply: not reported")
            return
        turn, heard = found
        turn.reported = True
        assert turn.reply_id is not None  # noqa: S101 - heard() matches only completed turns
        try:
            await self._api.report_spoken(turn.reply_id, heard, interrupted=interrupted)
        except Exception as exc:
            logger.warning("reporting what was spoken failed: %s", type(exc).__name__)
