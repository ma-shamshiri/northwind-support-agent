"""Long-lived resources created at startup and shared by all requests."""

from dataclasses import dataclass
from typing import cast

import httpx
from fastapi import Request
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from agent_core.context import HandoffRecorder, KnowledgeSearch
from agent_core.graph import Agent
from northwind_api.config import Settings
from northwind_api.sandboxes import SandboxProvisioner


@dataclass(frozen=True)
class AppState:
    settings: Settings
    engine: AsyncEngine
    session_factory: async_sessionmaker[AsyncSession]
    redis: Redis
    # One connection pool for every backoffice call, whichever token it carries.
    backoffice_http: httpx.AsyncClient
    sandboxes: SandboxProvisioner
    # None without an OpenAI key (and no injected test doubles): messages then get 503.
    agent: Agent | None
    knowledge: KnowledgeSearch | None
    handoffs: HandoffRecorder


def get_state(request: Request) -> AppState:
    # app.state is untyped; the lifespan in main.py is the only writer.
    return cast(AppState, request.app.state.resources)
