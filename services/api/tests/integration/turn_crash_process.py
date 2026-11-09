"""Child process for the turn takeover test (test_api_turn_leases.py).

Runs the real API app with an in-process backoffice and confirms a credit proposed
earlier: by posting the customer's "yes" (the model confirms it in the turn), or with
the Confirm button (`button`: the credit runs in a background action turn).
When the credit has been committed by the backoffice, the process ends with
os._exit: no exception, no cleanup, no lease release, as with a killed pod. The parent
then takes the turn over through the API.

Arguments arrive as one JSON object on stdin (not argv, so the test's throwaway tokens
do not show in the process list). The child prints the idempotency key it sent, then
exits with status 17.
"""

import asyncio
import json
import os
import sys
from typing import Any

import httpx
from pydantic import SecretStr

from agent_core.context import KnowledgeResult
from agent_core.testing import ScriptedChatModel, call
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_backoffice.config import Settings as BackofficeSettings
from northwind_backoffice.main import create_app as create_backoffice_app

CRASH_STATUS = 17


class _KillAfterCredit(httpx.AsyncBaseTransport):
    def __init__(self, inner: httpx.AsyncBaseTransport) -> None:
        self.inner = inner

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if request.method == "POST" and request.url.path.endswith("/credits"):
            response = await self.inner.handle_async_request(request)
            await response.aread()
            print(request.headers["Idempotency-Key"], flush=True)  # noqa: T201
            os._exit(CRASH_STATUS)
        return await self.inner.handle_async_request(request)


class _NoKnowledge:
    async def search(self, query: str) -> KnowledgeResult:
        raise AssertionError("not used")


async def main(args: dict[str, Any]) -> None:
    backoffice = create_backoffice_app(
        BackofficeSettings(
            _env_file=None,
            database_url=SecretStr(args["backoffice_database_url"]),
            agent_token=SecretStr(args["agent_token"]),
            admin_token=SecretStr(args["admin_token"]),
            provisioner_token=SecretStr(args["provisioner_token"]),
        )
    )
    settings = Settings(
        _env_file=None,
        database_url=SecretStr(args["database_url"]),
        redis_url=SecretStr(args["redis_url"]),
        backoffice_url="http://backoffice.test",
        backoffice_provisioner_token=SecretStr(args["provisioner_token"]),
        backoffice_agent_token=SecretStr(args["agent_token"]),
        turn_lease_seconds=args["lease_seconds"],
    )
    model = ScriptedChatModel(steps=[call("confirm_action", "ok", request_id=args["request_id"])])
    async with backoffice.router.lifespan_context(backoffice):
        transport = _KillAfterCredit(httpx.ASGITransport(app=backoffice))
        app = create_app(
            settings, backoffice_transport=transport, chat_model=model, knowledge=_NoKnowledge()
        )
        async with app.router.lifespan_context(app):
            api = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=api, base_url="http://api.test") as client:
                auth = {"Authorization": f"Bearer {args['token']}"}
                if args.get("button"):
                    # The Confirm button: the credit runs in a background action turn.
                    await client.post(
                        f"/v1/threads/{args['thread_id']}/action-requests"
                        f"/{args['request_id']}/confirm",
                        headers=auth,
                    )
                    await asyncio.sleep(30)  # the action turn ends the process
                else:
                    await client.post(
                        f"/v1/threads/{args['thread_id']}/messages",
                        json={
                            "client_message_id": args["client_message_id"],
                            "content": args["content"],
                        },
                        headers=auth,
                    )
    raise AssertionError("the turn should have been cut off")


if __name__ == "__main__":
    asyncio.run(main(json.loads(sys.stdin.read())))
