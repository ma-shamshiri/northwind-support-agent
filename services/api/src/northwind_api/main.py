"""FastAPI application factory.

Run locally: uv run uvicorn --factory northwind_api.main:create_app --reload
"""

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from langchain_core.language_models.chat_models import BaseChatModel
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from opentelemetry.instrumentation.httpx import AsyncOpenTelemetryTransport
from opentelemetry.metrics import Observation
from redis.asyncio import Redis

from agent_core.actions import ActionRunner
from agent_core.checkpoints import open_pool
from agent_core.context import KnowledgeSearch
from agent_core.graph import Agent
from agent_core.knowledge import KeywordRetriever, KnowledgeRetriever
from agent_core.resilience import CircuitBreaker
from agent_core.router import ModelOption
from northwind_api import __version__, agent, demo, turns
from northwind_api.action_service import ActionService
from northwind_api.config import Settings
from northwind_api.db import create_engine, create_session_factory
from northwind_api.errors import install_error_handlers
from northwind_api.limits import Limits, limit_settings
from northwind_api.routes import client_config, health, operator, sessions, threads, voice
from northwind_api.runner import TurnRunner
from northwind_api.sandboxes import SandboxProvisioner
from northwind_api.state import AppState
from northwind_api.turn_events import TurnEventBuffer
from northwind_api.voice import LiveKitRooms, VoiceRooms
from northwind_observability.logs import configure_logging
from northwind_observability.metrics import observe_spend
from northwind_observability.telemetry import (
    TELEMETRY,
    configure_telemetry,
    flush_telemetry,
    instrument_libraries,
)

logger = logging.getLogger(__name__)

# A finished turn's events stay this long, for a client reconnecting right at the end.
FINISHED_BUFFER_TTL_SECONDS = 120
# Longer than the longest blocking read (turn_events.DEFAULT_TIMINGS.ping_seconds).
REDIS_SOCKET_TIMEOUT_SECONDS = 30.0
REDIS_CONNECT_TIMEOUT_SECONDS = 5.0


@asynccontextmanager
async def resources(
    settings: Settings,
    *,
    backoffice_transport: httpx.AsyncBaseTransport | None = None,
    chat_model: BaseChatModel | None = None,
    knowledge: KnowledgeSearch | None = None,
    fallback_model: BaseChatModel | None = None,
    voice_rooms: VoiceRooms | None = None,
) -> AsyncIterator[AppState]:
    """Everything a turn needs: database, Redis, backoffice client, agent, runner. The
    app's lifespan and the worker (services/worker, the sweeper) both build it here,
    so a turn runs the same way in either process. Closes it all afterwards."""
    built: list[AppState] = []
    engine = create_engine(settings.database_url)
    redis = Redis.from_url(
        settings.redis_url.get_secret_value(),
        # Event readers block on XREAD for up to DEFAULT_TIMINGS.ping_seconds; the
        # socket timeout must be longer, or the read fails first. redis-py 8 made
        # 5 seconds the default (it was none before).
        socket_timeout=REDIS_SOCKET_TIMEOUT_SECONDS,
        socket_connect_timeout=REDIS_CONNECT_TIMEOUT_SECONDS,
    )
    backoffice_http = httpx.AsyncClient(
        base_url=settings.backoffice_url,
        timeout=httpx.Timeout(
            settings.backoffice_timeout_seconds,
            connect=min(2.0, settings.backoffice_timeout_seconds),
        ),
        # Spans for each backoffice call, and the trace context in its headers, so
        # the backoffice's spans join the customer turn's trace.
        transport=AsyncOpenTelemetryTransport(backoffice_transport or httpx.AsyncHTTPTransport()),
    )
    sessions = create_session_factory(engine)
    limits = Limits(redis, limit_settings(settings))
    observe_spend(
        lambda _: [Observation(limits.last_spend_usd)],  # what this process last read
        lambda _: [Observation(settings.spend_daily_limit_usd)],
    )
    # The checkpointer's own pool (agent_core.checkpoints); its tables must exist
    # (`northwind-api setup-checkpoints`) before the first turn.
    checkpoint_pool = open_pool(settings.database_url.get_secret_value())
    await checkpoint_pool.open()
    scripted = settings.agent_scripted_demo and chat_model is None
    if scripted:
        logger.warning(
            "SCRIPTED DEMO MODE: replies are canned and no OpenAI calls are made."
            " Never use this for real customers."
        )
    model = chat_model or (demo.demo_model() if scripted else agent.chat_model(settings))
    fallback = fallback_model
    if fallback is None and settings.agent_fallback_model and not scripted:
        fallback = agent.chat_model(settings, settings.agent_fallback_model)
        if fallback is None:
            logger.warning("AGENT_FALLBACK_MODEL is set, but its provider has no API key")
    embeddings = None if knowledge is not None or scripted else agent.embeddings(settings)
    search: KnowledgeSearch | None = knowledge
    if search is None:
        if scripted:
            search = KeywordRetriever(sessions)
        elif embeddings is not None:
            search = KnowledgeRetriever(sessions, embeddings)
    # The pool is typed for tuple rows; dict_row is set in its kwargs.
    checkpointer = AsyncPostgresSaver(checkpoint_pool)  # type: ignore[arg-type]
    the_agent = (
        Agent(
            model,
            model_name=settings.agent_model,
            checkpointer=checkpointer,
            limits=agent.limits(settings),
            fallback=(
                ModelOption(fallback, settings.agent_fallback_model or "fallback")
                if fallback is not None
                else None
            ),
        )
        if model is not None
        else None
    )
    # Action requests' own graphs (agent_core.actions), on the same checkpointer.
    action_service = ActionService(
        sessions=sessions,
        runner=ActionRunner(checkpointer),
        confirmation_ttl_seconds=settings.action_confirmation_ttl_seconds,
        approval_ttl_seconds=settings.action_approval_ttl_seconds,
    )
    turn_events = TurnEventBuffer(
        redis,
        ttl_seconds=settings.stream_buffer_ttl_seconds,
        finished_ttl_seconds=FINISHED_BUFFER_TTL_SECONDS,
    )
    runner = (
        TurnRunner(
            agent=the_agent,
            sessions=sessions,
            buffer=turn_events,
            # Resolved when a turn is taken over, after the state below exists.
            context_for=lambda thread_id, account_id: turns.context_for_account(
                built[0], account_id, thread_id
            ),
            timeout_seconds=settings.agent_turn_timeout_seconds,
            lease_seconds=settings.turn_lease_seconds,
            actions=action_service,
        )
        if the_agent is not None
        else None
    )
    state = AppState(
        settings=settings,
        engine=engine,
        session_factory=sessions,
        redis=redis,
        backoffice_http=backoffice_http,
        backoffice_breaker=CircuitBreaker("backoffice"),
        limits=limits,
        sandboxes=SandboxProvisioner(backoffice_http, settings.backoffice_provisioner_token),
        agent=the_agent,
        knowledge=search,
        handoffs=agent.HandoffStore(sessions),
        turn_events=turn_events,
        runner=runner,
        actions=action_service,
        checkpointer=checkpointer,
        voice_rooms=voice_rooms or _voice_rooms(settings),
    )
    built.append(state)
    try:
        yield state
    finally:
        # Runs after uvicorn has stopped accepting connections and has waited for
        # open responses (up to --timeout-graceful-shutdown).
        if runner is not None:
            await runner.shutdown(settings.shutdown_grace_seconds)
        if embeddings is not None:
            await embeddings.close()
        await checkpoint_pool.close()
        await backoffice_http.aclose()
        await redis.aclose()
        await engine.dispose()
        flush_telemetry()


def _voice_rooms(settings: Settings) -> VoiceRooms | None:
    """The LiveKit server from the settings, or None when voice is not configured."""
    key, secret = settings.livekit_api_key, settings.livekit_api_secret
    if settings.livekit_url is None or key is None or secret is None:
        return None
    return LiveKitRooms(
        settings.livekit_public_url or settings.livekit_url,
        key.get_secret_value(),
        secret.get_secret_value(),
        settings.voice_agent_name,
        server_url=settings.livekit_url,
    )


def create_app(
    settings: Settings | None = None,
    *,
    backoffice_transport: httpx.AsyncBaseTransport | None = None,
    chat_model: BaseChatModel | None = None,
    knowledge: KnowledgeSearch | None = None,
    fallback_model: BaseChatModel | None = None,
    voice_rooms: VoiceRooms | None = None,
) -> FastAPI:
    """Builds the app. Settings are read from the environment unless given (tests).

    Tests inject doubles: `backoffice_transport` routes backoffice calls to an
    in-process backoffice app (httpx.ASGITransport) or a stub, `chat_model` replaces
    the OpenAI model with a scripted one, and `knowledge` replaces the search that
    would embed queries with OpenAI. By default all three are real. `fallback_model`
    gives tests a scripted fallback model without the safety allowlist.
    """
    settings = settings or Settings()
    # Both are no-ops if already configured (a test runner's logging, in-memory
    # telemetry providers installed by tests).
    configure_logging("northwind-api", settings.log_level, settings.log_format)
    configure_telemetry("northwind-api", __version__, settings.otel_exporter_otlp_endpoint)
    instrument_libraries()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with resources(
            settings,
            backoffice_transport=backoffice_transport,
            chat_model=chat_model,
            knowledge=knowledge,
            fallback_model=fallback_model,
            voice_rooms=voice_rooms,
        ) as state:
            app.state.resources = state
            yield

    app = FastAPI(
        title="Northwind API", version=__version__, lifespan=lifespan, telemetry=TELEMETRY
    )
    install_error_handlers(app)
    # Explicit origins only (validated in Settings). No credentials mode: clients
    # authenticate with a bearer token, not cookies (ADR 0001).
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_allowed_origins,
        allow_methods=["GET", "POST", "DELETE"],
        # Last-Event-ID is not a CORS-safelisted header: without it here, the
        # browser could not resume an event stream across origins.
        allow_headers=["Authorization", "Content-Type", "Accept", "Last-Event-ID"],
        allow_credentials=False,
    )
    app.include_router(health.router)
    app.include_router(client_config.router)
    app.include_router(sessions.router)
    app.include_router(threads.router)
    app.include_router(operator.router)
    app.include_router(voice.router)
    return app
