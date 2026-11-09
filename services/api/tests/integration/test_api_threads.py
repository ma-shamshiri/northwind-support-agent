import asyncio
import uuid
from datetime import datetime

import httpx
import pytest
from langchain_core.messages import AIMessage
from sqlalchemy import Engine, text

from agent_core.testing import ScriptedChatModel, respond
from northwind_api.security import hash_password

pytestmark = pytest.mark.integration

OPERATOR_EMAIL = "op@example.com"
OPERATOR_PASSWORD = "operator-password-for-tests"


def _bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def _customer(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post("/v1/sessions/demo")
    assert response.status_code == 201
    return _bearer(response.json()["token"])


async def _operator(client: httpx.AsyncClient, engine: Engine) -> dict[str, str]:
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', :email, :hash)"
            ),
            {"id": uuid.uuid4(), "email": OPERATOR_EMAIL, "hash": hash_password(OPERATOR_PASSWORD)},
        )
    response = await client.post(
        "/v1/sessions/operator", json={"email": OPERATOR_EMAIL, "password": OPERATOR_PASSWORD}
    )
    assert response.status_code == 201
    return _bearer(response.json()["token"])


async def _thread(client: httpx.AsyncClient, auth: dict[str, str], title: str = "t") -> str:
    response = await client.post("/v1/threads", json={"title": title}, headers=auth)
    assert response.status_code == 201
    thread_id: str = response.json()["id"]
    return thread_id


def _message(content: str = "My internet is down.", client_id: str | None = None) -> dict[str, str]:
    return {"client_message_id": client_id or str(uuid.uuid4()), "content": content}


async def test_customer_creates_lists_and_reads_threads(client: httpx.AsyncClient) -> None:
    auth = await _customer(client)
    me = (await client.get("/v1/me", headers=auth)).json()

    created = await client.post("/v1/threads", json={"title": "No connection"}, headers=auth)
    assert created.status_code == 201
    thread = created.json()
    assert thread["owner_id"] == me["id"]
    assert thread["title"] == "No connection"
    assert thread["created_at"] == thread["updated_at"]

    untitled = await client.post("/v1/threads", json={}, headers=auth)
    assert untitled.json()["title"] is None

    listing = (await client.get("/v1/threads", headers=auth)).json()["items"]
    # Most recently updated first.
    assert [t["id"] for t in listing] == [untitled.json()["id"], thread["id"]]

    fetched = await client.get(f"/v1/threads/{thread['id']}", headers=auth)
    assert fetched.json() == thread


async def test_title_longer_than_200_characters_is_rejected(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/v1/threads", json={"title": "x" * 201}, headers=await _customer(client)
    )
    assert response.status_code == 422
    assert response.json()["error"]["details"][0]["loc"] == ["body", "title"]


async def test_customer_cannot_see_another_customers_thread(client: httpx.AsyncClient) -> None:
    owner, other = await _customer(client), await _customer(client)
    thread_id = await _thread(client, owner)
    await client.post(f"/v1/threads/{thread_id}/messages", json=_message(), headers=owner)
    missing_id = str(uuid.uuid4())

    for path in (f"/v1/threads/{thread_id}", f"/v1/threads/{thread_id}/messages"):
        denied = await client.get(path, headers=other)
        missing = await client.get(path.replace(thread_id, missing_id), headers=other)
        # 404, not 403, and identical to a thread that does not exist at all.
        assert denied.status_code == 404
        assert denied.json() == missing.json()

    posted = await client.post(f"/v1/threads/{thread_id}/messages", json=_message(), headers=other)
    assert posted.status_code == 404
    assert (await client.get("/v1/threads", headers=other)).json()["items"] == []
    # The owner's thread is unaffected: still one message and its reply.
    owner_view = await client.get(f"/v1/threads/{thread_id}/messages", headers=owner)
    assert [m["role"] for m in owner_view.json()["items"]] == ["user", "assistant"]


async def test_operator_reads_all_threads_but_cannot_write(
    client: httpx.AsyncClient, db_engine: Engine
) -> None:
    first, second = await _customer(client), await _customer(client)
    first_thread, second_thread = await _thread(client, first), await _thread(client, second)
    await client.post(f"/v1/threads/{first_thread}/messages", json=_message("hi"), headers=first)
    operator = await _operator(client, db_engine)

    listing = (await client.get("/v1/threads", headers=operator)).json()["items"]
    assert {t["id"] for t in listing} == {first_thread, second_thread}
    assert (await client.get(f"/v1/threads/{first_thread}", headers=operator)).status_code == 200
    messages = await client.get(f"/v1/threads/{first_thread}/messages", headers=operator)
    items = messages.json()["items"]
    assert [m["role"] for m in items] == ["user", "assistant"]
    assert items[0]["content"] == "hi"

    create = await client.post("/v1/threads", json={}, headers=operator)
    post = await client.post(
        f"/v1/threads/{first_thread}/messages", json=_message(), headers=operator
    )
    for response in (create, post):
        assert response.status_code == 403
        assert response.json()["error"]["code"] == "forbidden"


async def test_threads_require_authentication(client: httpx.AsyncClient) -> None:
    thread_id = str(uuid.uuid4())
    for method, path in (
        ("GET", "/v1/threads"),
        ("POST", "/v1/threads"),
        ("GET", f"/v1/threads/{thread_id}"),
        ("GET", f"/v1/threads/{thread_id}/messages"),
        ("POST", f"/v1/threads/{thread_id}/messages"),
    ):
        assert (await client.request(method, path, json={})).status_code == 401


async def test_malformed_thread_id_is_a_validation_error(client: httpx.AsyncClient) -> None:
    response = await client.get("/v1/threads/not-a-uuid", headers=await _customer(client))
    assert response.status_code == 422


async def test_retried_message_returns_the_original(client: httpx.AsyncClient) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    body = _message("Router lights are red.")

    first = await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)
    retry = await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)
    assert first.status_code == 201
    assert retry.status_code == 200
    assert retry.json() == first.json()
    user_message = first.json()["user_message"]
    assert user_message["role"] == "user"
    assert user_message["client_message_id"] == body["client_message_id"]

    listing = await client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
    assert listing.json()["items"] == [user_message, *first.json()["replies"]]


async def test_reused_client_message_id_with_other_content_conflicts(
    client: httpx.AsyncClient,
) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    client_id = str(uuid.uuid4())
    await client.post(
        f"/v1/threads/{thread_id}/messages", json=_message("first", client_id), headers=auth
    )
    response = await client.post(
        f"/v1/threads/{thread_id}/messages", json=_message("different", client_id), headers=auth
    )
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "idempotency_conflict"
    listing = await client.get(f"/v1/threads/{thread_id}/messages", headers=auth)
    items = listing.json()["items"]
    assert [m["content"] for m in items if m["role"] == "user"] == ["first"]


async def test_same_client_message_id_in_another_thread_is_a_new_message(
    client: httpx.AsyncClient,
) -> None:
    auth = await _customer(client)
    first, second = await _thread(client, auth), await _thread(client, auth)
    body = _message()
    one = await client.post(f"/v1/threads/{first}/messages", json=body, headers=auth)
    two = await client.post(f"/v1/threads/{second}/messages", json=body, headers=auth)
    assert (one.status_code, two.status_code) == (201, 201)
    assert one.json()["user_message"]["id"] != two.json()["user_message"]["id"]


async def test_only_new_messages_update_the_thread(client: httpx.AsyncClient) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)

    async def updated_at() -> datetime:
        thread = (await client.get(f"/v1/threads/{thread_id}", headers=auth)).json()
        return datetime.fromisoformat(thread["updated_at"])

    created = await updated_at()
    body = _message()
    message = await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)
    after_new = await updated_at()
    assert after_new > created
    assert after_new >= datetime.fromisoformat(message.json()["user_message"]["created_at"])

    retry = await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)
    assert retry.status_code == 200
    assert await updated_at() == after_new


async def test_messages_are_listed_oldest_first(client: httpx.AsyncClient) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    for content in ("one", "two", "three"):
        await client.post(f"/v1/threads/{thread_id}/messages", json=_message(content), headers=auth)
    listing = await client.get(f"/v1/threads/{thread_id}/messages?limit=3", headers=auth)
    items = listing.json()["items"]
    # Each message is followed by its reply.
    assert [m["role"] for m in items] == ["user", "assistant", "user"]
    assert [items[0]["content"], items[2]["content"]] == ["one", "two"]


@pytest.mark.parametrize(
    "body",
    [
        {"content": "no client id"},
        {"client_message_id": "not-a-uuid", "content": "x"},
        {"client_message_id": str(uuid.uuid4()), "content": ""},
        {"client_message_id": str(uuid.uuid4()), "content": "   "},
        {"client_message_id": str(uuid.uuid4()), "content": "x" * 8001},
    ],
)
async def test_invalid_message_is_rejected(client: httpx.AsyncClient, body: dict[str, str]) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    response = await client.post(f"/v1/threads/{thread_id}/messages", json=body, headers=auth)
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "validation_error"


async def test_concurrent_identical_requests_store_one_message(
    client: httpx.AsyncClient, db_engine: Engine, chat_model: ScriptedChatModel
) -> None:
    auth = await _customer(client)
    thread_id = await _thread(client, auth)
    body = _message("sent twice at once")
    path = f"/v1/threads/{thread_id}/messages"

    async def slow(messages: object) -> AIMessage:
        # Keeps the first turn running while the duplicate arrives.
        await asyncio.sleep(0.5)
        return respond("Answered once.")

    chat_model.steps.append(slow)
    async with asyncio.timeout(10):
        responses = await asyncio.gather(
            client.post(path, json=body, headers=auth),
            client.post(path, json=body, headers=auth),
        )
    assert sorted(r.status_code for r in responses) == [201, 409]
    busy = next(r for r in responses if r.status_code == 409)
    assert busy.json()["error"]["code"] == "turn_in_progress"
    assert busy.headers["Retry-After"] == "2"
    retry = await client.post(path, json=body, headers=auth)
    assert retry.status_code == 200
    first = next(r for r in responses if r.status_code == 201)
    assert retry.json() == first.json()
    with db_engine.connect() as conn:
        assert conn.scalar(text("SELECT count(*) FROM messages WHERE role = 'user'")) == 1
        assert conn.scalar(text("SELECT count(*) FROM agent_turns")) == 1
    assert len(chat_model.calls) == 1
