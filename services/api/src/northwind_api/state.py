"""Long-lived resources created at startup and shared by all requests."""

from dataclasses import dataclass
from typing import cast

import httpx
from fastapi import Request
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from agent_core.context import HandoffRecorder, KnowledgeSearch
from agent_core.graph import Agent
from agent_core.resilience import CircuitBreaker
from northwind_api.action_service import ActionService
from northwind_api.config import Settings
from northwind_api.limits import Limits
from northwind_api.runner import TurnRunner
from northwind_api.sandboxes import SandboxProvisioner
from northwind_api.turn_events import TurnEventBuffer
from northwind_api.voice import VoiceRooms


@dataclass(frozen=True)
class AppState:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    # One connection pool for every backoffice call, whichever token it carries.
    backoffice_http: httpx.AsyncClient
    # One breaker for every turn of this process: failures of one turn open it for all.
    backoffice_breaker: CircuitBreaker
    # Rate limits, token budgets and the spending kill switch (limits.py).
    limits: Limits
    sandboxes: SandboxProvisioner
    # None without an OpenAI key (and no injected test doubles): messages then get 503.
    agent: Agent | None
    knowledge: KnowledgeSearch | None
    handoffs: HandoffRecorder
    turn_events: TurnEventBuffer
    # None when there is no agent.
    runner: TurnRunner | None
    actions: ActionService | None = None
    # For deleting a thread's checkpoints (retention, in the worker).
    checkpointer: AsyncPostgresSaver | None = None
    # The LiveKit server (milestone E); None without its settings: calls get 503.
    voice_rooms: VoiceRooms | None = None


def get_state(request: Request) -> AppState:
    # app.state is untyped; the lifespan in main.py is the only writer.
    return cast(AppState, request.app.state.resources)
