"""A primary model outage through the API: the fallback answers, and it is counted."""

import uuid

import httpx
import pytest

from agent_core.testing import ScriptedChatModel, respond
from northwind_api.config import Settings
from northwind_api.main import create_app
from northwind_observability.testing import Metrics

pytestmark = pytest.mark.integration


async def test_a_primary_outage_is_answered_by_the_fallback(
    settings: Settings,
    backoffice_transport: httpx.AsyncBaseTransport,
    knowledge: object,
    metrics: Metrics,
) -> None:
    primary = ScriptedChatModel(steps=[TimeoutError()])
    fallback = ScriptedChatModel(steps=[respond("The fallback model answered.")])
    app = create_app(
        settings,
        backoffice_transport=backoffice_transport,
        chat_model=primary,
        knowledge=knowledge,  # type: ignore[arg-type]
        fallback_model=fallback,
    )
    before = metrics.value("degraded.events", mode="model_fallback")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            session = await client.post("/v1/sessions/demo", json={"scenario": "billing_question"})
            auth = {"Authorization": f"Bearer {session.json()['token']}"}
            thread = (await client.post("/v1/threads", json={}, headers=auth)).json()["id"]
            response = await client.post(
                f"/v1/threads/{thread}/messages",
                json={"client_message_id": str(uuid.uuid4()), "content": "Hello"},
                headers=auth,
            )

    assert response.status_code == 201, response.text
    [reply] = response.json()["replies"]
    assert (reply["kind"], reply["content"]) == ("answer", "The fallback model answered.")
    assert len(primary.calls) == 1
    assert metrics.value("degraded.events", mode="model_fallback") == before + 1
