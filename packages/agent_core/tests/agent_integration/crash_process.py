"""Child process for the process-kill crash test (test_agent_core_crash_resume.py).

Runs one agent turn with the Postgres checkpointer and an in-process backoffice. When
the tools node sends the credit, the process ends with os._exit: no exception, no
cleanup, no chance for LangGraph to save anything on the way out, as with a killed
pod or a power loss. Only what was committed before that moment survives.

Arguments arrive as one JSON object on stdin (not argv, so the test's throwaway tokens
do not show in the process list). The child prints the idempotency key it sent, then
exits with status 17.
"""

import asyncio
import json
import os
import sys
import uuid
from typing import Any

import httpx
from langchain_core.messages import AIMessage, BaseMessage, ToolMessage
from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from pydantic import SecretStr

from agent_core.backoffice import BackofficeClient
from agent_core.checkpoints import open_pool
from agent_core.context import AgentContext, KnowledgeResult
from agent_core.graph import Agent
from agent_core.testing import ScriptedChatModel, call
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_backoffice.main import create_app

CRASH_STATUS = 17


class _Killer(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport, *, after_commit: bool) -> None:
        self.inner = inner
        self.after_commit = after_commit

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/credits"):
            if self.after_commit:
                response = await self.inner.handle_async_request(request)
                await response.aread()
            print(request.headers["Idempotency-Key"], flush=True)  # noqa: T201
            os._exit(CRASH_STATUS)
        return await self.inner.handle_async_request(request)


class _NoKnowledge:
    async def search(self, query: str) -> KnowledgeResult:
        raise AssertionError("not used")


class _NoHandoffs:
    async def record(
        self, thread_id: uuid.UUID, tool_call_id: str, reason: str, summary: str
    ) -> str:
        raise AssertionError("not used")


def _credit(messages: list[BaseMessage]) -> AIMessage:
    result = next(m for m in messages if isinstance(m, ToolMessage) and m.tool_call_id == "inv")
    invoice = json.loads(result.text.split("\n")[1])[0]["id"]
    return call(
        "issue_credit", "credit", invoice_id=invoice, amount_cents=500, reason_code="service_issue"
    )


async def main(args: dict[str, Any]) -> None:
    settings = BackofficeSettings(
        _env_file=None,
        database_url=SecretStr(args["backoffice_database_url"]),
        agent_token=SecretStr(args["agent_token"]),
        admin_token=SecretStr(args["admin_token"]),
        provisioner_token=SecretStr(args["provisioner_token"]),
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = _Killer(httpx.ASGITransport(app=app), after_commit=args["after_commit"])
        http = httpx.AsyncClient(transport=transport, base_url="http://backoffice.test")
        ctx = AgentContext(
            thread_id=uuid.UUID(args["thread_id"]),
            account_id=uuid.UUID(args["account_id"]),
            backoffice=BackofficeClient(http, settings.agent_token),
            knowledge=_NoKnowledge(),
            handoffs=_NoHandoffs(),
        )
        pool = open_pool(args["checkpoint_database_url"], max_size=2)
        await pool.open()
        model = ScriptedChatModel(steps=[call("list_invoices", "inv"), _credit])
        # The pool is typed for tuple rows; dict_row is set in its connection kwargs.
        agent = Agent(model, model_name="scripted", checkpointer=AsyncPostgresSaver(pool))  # type: ignore[arg-type]
        await agent.run(ctx, "Please credit $5 for yesterday")
    raise AssertionError("the turn should have been cut off")


if __name__ == "__main__":
    asyncio.run(main(json.loads(sys.stdin.read())))
