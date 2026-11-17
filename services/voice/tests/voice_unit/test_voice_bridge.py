"""The bridge between a call and the API, with the API and the clock faked: no audio,
no LiveKit, no key. Transcripts stand in for speech-to-text, and the yielded text is
what text-to-speech would be given."""

import asyncio
import json
from collections.abc import Iterator
from typing import Any

import httpx
import pytest

from northwind_voice.api import VoiceApi
from northwind_voice.bridge import (
    APOLOGY,
    FLUSH,
    RESTART,
    SLOW_DOWN,
    Flush,
    SpokenReporter,
    TurnBridge,
)

THREAD = "5b8f3c1e-0000-4000-8000-000000000001"


def _sse(*events: tuple[str, dict[str, Any]]) -> bytes:
    return "".join(
        f"id: {n}\nevent: {kind}\ndata: {json.dumps(data)}\n\n"
        for n, (kind, data) in enumerate(events)
    ).encode()


class FakeApi:
    """The API's message route and spoken route, answering with a scripted turn."""

    def __init__(self, body: bytes = b"", status: int = 201) -> None:
        self.body, self.status = body, status
        self.posted: list[dict[str, Any]] = []
        self.spoken: list[tuple[str, dict[str, Any]]] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"] == "Bearer the-grant"
        if request.url.path.endswith("/spoken"):
            self.spoken.append((request.url.path.split("/")[-2], json.loads(request.content)))
            return httpx.Response(200, json={})
        self.posted.append(json.loads(request.content))
        return httpx.Response(
            self.status, content=self.body, headers={"content-type": "text/event-stream"}
        )


def _bridge(fake: FakeApi, ack_delay: float = 10.0) -> tuple[TurnBridge, VoiceApi]:
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), base_url="http://api")
    api = VoiceApi(client, "the-grant", THREAD)
    return TurnBridge(api, ack_delay=ack_delay), api


async def _said(bridge: TurnBridge, transcript: str) -> list[str]:
    """The text given to text-to-speech, without the flush marks."""
    return [text async for text in bridge.speak(transcript) if isinstance(text, str)]


def _completed(content: str, reply_id: str = "r1") -> tuple[str, dict[str, Any]]:
    return (
        "turn.completed",
        {"status": "completed", "replies": [{"id": reply_id, "content": content}]},
    )


async def test_the_customer_words_are_posted_and_the_reply_streamed() -> None:
    fake = FakeApi(
        _sse(
            ("turn.started", {}),
            ("reply.delta", {"text": "Your plan is "}),
            ("reply.delta", {"text": "Fiber 300."}),
            _completed("Your plan is Fiber 300."),
        )
    )
    bridge, _ = _bridge(fake)

    said = await _said(bridge, "Which plan am I on?")

    assert fake.posted[0]["content"] == "Which plan am I on?"
    assert "".join(said) == "Your plan is Fiber 300."


async def test_the_read_back_written_after_the_stream_is_spoken_too() -> None:
    read_back = (
        " To confirm: A five dollars service credit. Please say yes to confirm, or no to cancel."
    )
    fake = FakeApi(
        _sse(
            ("reply.delta", {"text": "I can add a credit."}),
            _completed("I can add a credit." + read_back),
        )
    )
    bridge, _ = _bridge(fake)

    said = await _said(bridge, "Could I get a credit?")

    assert said == ["I can add a credit.", read_back]


async def test_a_slow_tool_gets_one_acknowledgement_from_its_label() -> None:
    gate = asyncio.Event()
    body = _sse(
        ("tool.activity", {"label": "Checking your connection history"}),
        ("tool.activity", {"label": "Checking your connection history"}),
    )
    rest = _sse(("reply.delta", {"text": "No drops today."}), _completed("No drops today."))

    async def stream() -> Any:
        yield body
        await gate.wait()
        yield rest

    class Slow(FakeApi):
        def handler(self, request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                201, content=stream(), headers={"content-type": "text/event-stream"}
            )

    bridge, _ = _bridge(Slow(), ack_delay=0.05)
    said: list[str | Flush] = []
    async for text in bridge.speak("Any drops?"):
        said.append(text)
        gate.set()

    # Flushed: spoken now, not held by the sentence tokenizer until the reply comes.
    assert said == ["One moment, checking your connection history. ", FLUSH, "No drops today."]


async def test_no_acknowledgement_when_the_reply_comes_quickly() -> None:
    fake = FakeApi(
        _sse(
            ("tool.activity", {"label": "Checking your account"}),
            ("reply.delta", {"text": "All fine."}),
            _completed("All fine."),
        )
    )
    bridge, _ = _bridge(fake, ack_delay=5.0)

    assert await _said(bridge, "Is my account ok?") == ["All fine."]


@pytest.mark.parametrize(("status", "said"), [(429, SLOW_DOWN), (503, APOLOGY), (409, APOLOGY)])
async def test_a_refused_message_is_answered_out_loud(status: int, said: str) -> None:
    bridge, _ = _bridge(FakeApi(status=status))

    assert await _said(bridge, "Hello?") == [said]


async def test_a_restarted_turn_is_corrected_out_loud() -> None:
    fake = FakeApi(
        _sse(
            ("reply.delta", {"text": "Your bill is"}),
            ("turn.restarted", {"reason": "takeover"}),
            ("reply.delta", {"text": "Your bill is $45.00."}),
            _completed("Your bill is $45.00."),
        )
    )
    bridge, _ = _bridge(fake)

    assert await _said(bridge, "My bill?") == ["Your bill is", RESTART, "Your bill is $45.00."]


async def _spoken_turn(content: str, *, ack: bool = False) -> tuple[FakeApi, SpokenReporter]:
    events = [("reply.delta", {"text": content}), _completed(content)]
    fake = FakeApi(_sse(*events))
    bridge, api = _bridge(fake)
    await _said(bridge, "question")
    if ack:
        bridge.recent[-1].before.append("One moment, checking your account. ")
    return fake, SpokenReporter(api, bridge)


async def test_what_was_heard_is_reported_without_the_acknowledgement() -> None:
    fake, reporter = await _spoken_turn("Your plan is Fiber 300. It costs $45.00.", ack=True)

    await reporter.report(
        "One moment, checking your account. Your plan is Fiber 300.", interrupted=True
    )

    assert fake.spoken == [("r1", {"spoken": "Your plan is Fiber 300.", "interrupted": True})]


def _cases() -> Iterator[tuple[str, bool]]:
    yield "Your plan is free.", True  # not what the agent said
    yield "Your plan is Fiber 300.", False  # cut short, yet claimed complete


@pytest.mark.parametrize(("played", "interrupted"), list(_cases()))
async def test_played_text_that_does_not_match_is_not_reported(
    played: str, interrupted: bool
) -> None:
    fake, reporter = await _spoken_turn("Your plan is Fiber 300. It costs $45.00.")

    await reporter.report(played, interrupted=interrupted)

    assert fake.spoken == []  # unreported counts as not heard


async def test_a_reply_played_to_the_end_is_reported_whole() -> None:
    fake, reporter = await _spoken_turn("All fine.")

    await reporter.report("All fine.", interrupted=False)

    assert fake.spoken == [("r1", {"spoken": "All fine.", "interrupted": False})]


def test_speech_needs_the_openai_key() -> None:
    from pydantic import SecretStr

    from northwind_voice.config import VoiceSettings
    from northwind_voice.providers import SpeechNotConfiguredError, speech

    with pytest.raises(SpeechNotConfiguredError):
        speech(VoiceSettings(_env_file=None, openai_api_key=None))
    hearing, speaking = speech(
        VoiceSettings(_env_file=None, openai_api_key=SecretStr("test-key-not-real"))
    )
    assert (hearing.model, speaking.model) == ("gpt-transcribe", "gpt-4o-mini-tts")


class HeldApi:
    """The first turn's stream is held open until released, like a turn still running
    in the API after LiveKit abandoned its reply; later posts are answered at once."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.first_finished = False
        self.posted: list[str] = []
        self.first_finished_when_posted: list[bool] = []

    async def handler(self, request: httpx.Request) -> httpx.Response:
        self.posted.append(json.loads(request.content)["content"])
        self.first_finished_when_posted.append(self.first_finished)
        if len(self.posted) == 1:
            return httpx.Response(201, content=self._held(), headers=_STREAM)
        return httpx.Response(201, content=_sse(_completed("Try a restart.")), headers=_STREAM)

    async def _held(self) -> Any:
        await self.release.wait()
        yield _sse(_completed("Hello, how can I help?"))
        self.first_finished = True


_STREAM = {"content-type": "text/event-stream"}


def _held_bridge(fake: HeldApi, previous_wait: float) -> TurnBridge:
    client = httpx.AsyncClient(transport=httpx.MockTransport(fake.handler), base_url="http://api")
    return TurnBridge(VoiceApi(client, "the-grant", THREAD), previous_wait=previous_wait)


async def test_words_after_an_abandoned_reply_wait_for_its_api_turn() -> None:
    # "Hi." is committed as a turn, then "My internet keeps dropping." arrives: LiveKit
    # abandons the first reply, but its API turn still holds the thread (409 if posted).
    fake = HeldApi()
    bridge = _held_bridge(fake, previous_wait=5.0)
    first = asyncio.create_task(_said(bridge, "Hi."))
    await asyncio.sleep(0.05)
    first.cancel()  # what LiveKit does to the llm_node of a superseded turn

    second = asyncio.create_task(_said(bridge, "My internet keeps dropping."))
    await asyncio.sleep(0.05)
    assert fake.posted == ["Hi."]  # not posted while the first API turn runs

    fake.release.set()
    said = await second

    assert fake.posted == ["Hi.", "My internet keeps dropping."]
    assert fake.first_finished_when_posted == [False, True]
    assert "".join(said) == "Try a restart."


async def test_a_previous_turn_that_never_ends_is_given_up_on() -> None:
    fake = HeldApi()
    bridge = _held_bridge(fake, previous_wait=0.05)
    first = asyncio.create_task(_said(bridge, "Hi."))
    await asyncio.sleep(0.05)
    first.cancel()

    said = await _said(bridge, "My internet keeps dropping.")

    assert fake.posted == ["Hi.", "My internet keeps dropping."]
    assert "".join(said) == "Try a restart."


async def test_a_reply_talked_over_is_reported_after_the_next_turn_started() -> None:
    # Barge-in: the customer's words start the next turn before LiveKit reports what
    # played of the reply they talked over.
    fake = FakeApi(_sse(("reply.delta", {"text": "Restart it."}), _completed("Restart it.")))
    bridge, api = _bridge(fake)
    await _said(bridge, "What can I try?")
    fake.body = _sse(("reply.delta", {"text": "Glad to help."}), _completed("Glad to help.", "r2"))
    await _said(bridge, "Stop, thanks.")
    reporter = SpokenReporter(api, bridge)

    await reporter.report("Restart", interrupted=True)
    await reporter.report("Glad to help.", interrupted=False)
    await reporter.report("Restart", interrupted=True)  # once per turn

    assert fake.spoken == [
        ("r1", {"spoken": "Restart", "interrupted": True}),
        ("r2", {"spoken": "Glad to help.", "interrupted": False}),
    ]
