"""The voice worker: one LiveKit Agents session per call (ADR 0009).

    uv run northwind-voice start     # or `dev` for reloading; `download-files` first

LiveKit dispatches the worker to a call's room with the call's grant in the job's
metadata (the API's voice.py). The session hears the customer (Silero VAD and
speech-to-text), and its `llm_node` asks the API instead of a model, so every turn
goes through the agent, its rules and its limits like a typed one.
"""

import asyncio
import functools
import json
import logging
from collections.abc import AsyncIterable, Callable
from typing import Any

import httpx
from livekit.agents import (
    Agent,
    AgentServer,
    AgentSession,
    ConversationItemAddedEvent,
    FlushSentinel,
    JobContext,
    JobProcess,
    ModelSettings,
    cli,
    llm,
)
from livekit.agents.cli import cli as livekit_cli
from livekit.plugins import silero

from northwind_observability.logs import configure_logging
from northwind_voice.api import VoiceApi
from northwind_voice.bridge import Flush, SpokenReporter, TurnBridge
from northwind_voice.config import VoiceSettings
from northwind_voice.providers import speech

logger = logging.getLogger(__name__)

GREETING = "Hello, this is Northwind Fiber support. How can I help?"
# How long a stopping worker waits for calls in progress (LiveKit's default is an
# hour). A rolling update waits this long for a call before ending it; the pod's
# termination grace period is set just above it (deploy/k8s). Calls in the demo are
# short, and a longer wait would hold every rollout.
DRAIN_TIMEOUT_SECONDS = 120
METRICS_PREFIX = "voice turn metrics"


class ApiBackedLLM(llm.LLM[Any]):
    """Stands in for a model: LiveKit replies to a finished turn only when the
    session has an LLM (agent_activity, 1.8.8), but `llm_node` below never calls it."""

    @property
    def provider(self) -> str:
        return "northwind-api"

    def chat(self, **_: Any) -> llm.LLMStream:
        raise NotImplementedError("the voice agent's llm_node asks the API, not a model")


class NorthwindVoiceAgent(Agent):
    def __init__(self, bridge: TurnBridge) -> None:
        # The instructions are the API's: the agent core sees every turn.
        super().__init__(instructions="Answers come from the Northwind API.")
        self._bridge = bridge

    async def llm_node(
        self, chat_ctx: llm.ChatContext, tools: list[Any], model_settings: ModelSettings
    ) -> AsyncIterable[str | FlushSentinel]:
        transcript = _latest_customer_words(chat_ctx)
        if not transcript:
            return
        async for text in self._bridge.speak(transcript):
            yield FlushSentinel() if isinstance(text, Flush) else text


def _latest_customer_words(chat_ctx: llm.ChatContext) -> str:
    for item in reversed(chat_ctx.items):
        if isinstance(item, llm.ChatMessage) and item.role == "user":
            return (item.text_content or "").strip()
    return ""


def _prewarm(proc: JobProcess) -> None:
    proc.userdata["vad"] = silero.VAD.load()


async def entry(ctx: JobContext) -> None:
    """One call. Module level: LiveKit starts each job in a process of its own, which
    imports this function by name and reads the settings itself."""
    settings = VoiceSettings()
    metadata = json.loads(ctx.job.metadata or "{}")
    client = httpx.AsyncClient(base_url=settings.voice_api_url)
    api = VoiceApi(client, metadata["grant"], metadata["thread_id"])
    bridge = TurnBridge(api, ack_delay=settings.voice_ack_delay_seconds)
    reporter = SpokenReporter(api, bridge)
    hearing, speaking = speech(settings)
    session: AgentSession[None] = AgentSession(
        stt=hearing,
        tts=speaking,
        llm=ApiBackedLLM(),
        vad=ctx.proc.userdata["vad"],
        turn_handling={
            "endpointing": {"min_delay": settings.voice_min_endpointing_delay_seconds},
            # Off: a speculative reply would post the customer's words to the API,
            # possibly a confirmation, before they finished speaking (ADR 0009).
            "preemptive_generation": {"enabled": False},
        },
    )
    pending: set[asyncio.Task[None]] = set()

    @session.on("conversation_item_added")
    def _added(event: ConversationItemAddedEvent) -> None:
        item = event.item
        if not isinstance(item, llm.ChatMessage):
            return
        # Per-turn latency per stage (LiveKit's metrics: numbers only, never the text),
        # read by evals/voice/measure.py against the budget (decision 45).
        # Durations only, in milliseconds' precision: the epoch timestamps are not
        # needed, and long digit runs would be masked by the log redaction.
        numbers = {
            k: round(v, 3)
            for k, v in dict(item.metrics or {}).items()
            if isinstance(v, int | float) and not k.endswith("_at")
        }
        logger.info("%s %s", METRICS_PREFIX, json.dumps({"role": item.role} | numbers))
        if item.role == "assistant":
            task = asyncio.create_task(
                reporter.report(item.text_content or "", interrupted=bool(item.interrupted))
            )
            pending.add(task)
            task.add_done_callback(pending.discard)

    async def _end() -> None:
        await asyncio.gather(*pending, return_exceptions=True)
        await api.end_call()
        await client.aclose()

    ctx.add_shutdown_callback(_end)
    await ctx.connect()
    await session.start(agent=NorthwindVoiceAgent(bridge), room=ctx.room)
    session.say(GREETING, add_to_chat_ctx=False)


def build_server(settings: VoiceSettings) -> AgentServer:
    key, secret = settings.livekit_api_key, settings.livekit_api_secret
    server = AgentServer(
        ws_url=settings.livekit_url,
        api_key=key.get_secret_value() if key else None,
        api_secret=secret.get_secret_value() if secret else None,
        setup_fnc=_prewarm,
        drain_timeout=DRAIN_TIMEOUT_SECONDS,
    )
    server.rtc_session(entry, agent_name=settings.voice_agent_name)
    return server


def keep_only_our_log_handlers() -> None:
    """Stops LiveKit's CLI from adding a second, unredacted root log handler.

    `start` calls `setup_logging`, which adds its own JSON handler on stdout and sets
    the root level. With ours already on the root logger, every line went out twice,
    and LiveKit's copy is not redacted. The wrapper keeps the rest of its setup
    (quieter third-party loggers, plugin log levels), then removes any root handler it
    added and restores our level. Records forwarded from job processes are emitted
    through the root handlers too, so they are covered. Relies on the exact LiveKit pin
    (services/voice/pyproject.toml): the function is looked up where the CLI calls it.
    """
    namespace = vars(livekit_cli)  # the name is imported there, not exported
    original: Callable[..., None] = namespace["setup_logging"]

    @functools.wraps(original)
    def setup_logging(*args: Any, **kwargs: Any) -> None:
        root = logging.getLogger()
        ours, level = list(root.handlers), root.level
        original(*args, **kwargs)
        for handler in [h for h in root.handlers if h not in ours]:
            root.removeHandler(handler)
        root.setLevel(level)

    namespace["setup_logging"] = setup_logging


def main() -> None:
    settings = VoiceSettings()
    configure_logging("northwind-voice", settings.log_level, settings.log_format)
    keep_only_our_log_handlers()
    cli.run_app(build_server(settings))


if __name__ == "__main__":
    main()
