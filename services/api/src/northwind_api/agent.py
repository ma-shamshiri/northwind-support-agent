"""Builds the agent's dependencies from settings: chat model, knowledge search, handoffs.

Model construction lives here, where the configuration lives, so agent_core stays
provider-neutral: it sees LangChain's chat-model interface only. Each model's provider
comes from agent_core.pricing.PROVIDERS. The SDKs' own retries are off: the router
(agent_core.router) is the one layer that retries or falls back.
"""

import uuid

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_openai import ChatOpenAI
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from agent_core import pricing
from agent_core.graph import AgentLimits
from northwind_api.config import Settings
from northwind_api.models import HandoffRequest
from northwind_knowledge.embeddings import (
    DEFAULT_RETRIEVAL_DIMENSIONS,
    DEFAULT_RETRIEVAL_MODEL,
    OpenAIEmbeddings,
)

# Gemini's thinking budget in tokens for AGENT_REASONING_EFFORT; thinking is billed as
# output and counts against AGENT_MAX_OUTPUT_TOKENS.
_GEMINI_THINKING_BUDGET = {"none": 0, "low": 512, "medium": 2048, "high": 8192}


def chat_model(settings: Settings, name: str | None = None) -> BaseChatModel | None:
    """The chat model `name` (default AGENT_MODEL), or None without its provider's key."""
    name = name or settings.agent_model
    provider = pricing.provider_of(name)
    if provider == "google":
        if settings.google_api_key is None:
            return None
        return ChatGoogleGenerativeAI(
            model=name,
            api_key=settings.google_api_key,
            max_tokens=settings.agent_max_output_tokens,
            thinking_budget=(
                _GEMINI_THINKING_BUDGET[settings.agent_reasoning_effort]
                if settings.agent_reasoning_effort
                else None
            ),
            temperature=settings.agent_temperature,
            timeout=settings.agent_model_timeout_seconds,
            retries=0,
        )
    if settings.openai_api_key is None:
        return None
    return ChatOpenAI(
        model=name,
        api_key=settings.openai_api_key,
        max_completion_tokens=settings.agent_max_output_tokens,
        reasoning_effort=settings.agent_reasoning_effort,
        temperature=settings.agent_temperature,
        timeout=settings.agent_model_timeout_seconds,
        max_retries=0,
        # The graph streams every model call; without this, streamed responses from
        # the Chat Completions API carry no token usage, and cost would go unrecorded.
        stream_usage=True,
    )


def limits(settings: Settings) -> AgentLimits:
    return AgentLimits(
        max_model_calls=settings.agent_max_model_calls,
        model_timeout_seconds=settings.agent_model_timeout_seconds,
        model_max_retries=settings.agent_model_max_retries,
        prefetch=settings.agent_prefetch,
    )


def embeddings(settings: Settings) -> OpenAIEmbeddings | None:
    """Query embeddings with the model and size the knowledge base was ingested with
    (ADR 0003); a different model would find nothing."""
    if settings.openai_api_key is None:
        return None
    return OpenAIEmbeddings(
        settings.openai_api_key.get_secret_value(),
        model=DEFAULT_RETRIEVAL_MODEL,
        dimensions=DEFAULT_RETRIEVAL_DIMENSIONS,
        # One layer of retries only, and for a query that is keyword search
        # (agent_core.knowledge): the SDK's own retries would only delay it.
        max_retries=0,
    )


class HandoffStore:
    """Records handoff requests in `handoff_requests`. The same (thread, tool call)
    recorded twice, as a resumed run does, is one case with one reference."""

    def __init__(self, sessions: async_sessionmaker[AsyncSession]) -> None:
        self._sessions = sessions

    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str:
        async with self._sessions() as db:
            await db.execute(
                insert(HandoffRequest)
                .values(
                    id=uuid.uuid4(),
                    thread_id=thread_id,
                    tool_call_id=tool_call_id,
                    reason=reason,
                    summary=summary,
                )
                .on_conflict_do_nothing(
                    index_elements=[HandoffRequest.thread_id, HandoffRequest.tool_call_id]
                )
            )
            case_id = await db.scalar(
                select(HandoffRequest.id).where(
                    HandoffRequest.thread_id == thread_id,
                    HandoffRequest.tool_call_id == tool_call_id,
                )
            )
            await db.commit()
        return f"HO-{str(case_id)[:8].upper()}"
