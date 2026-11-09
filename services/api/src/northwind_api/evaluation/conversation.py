"""Runs one scenario through the API in process and records what happened.

The customer's steps go through the same routes as the browser: a demo session with
the scenario's sandbox, threads, messages, the Confirm button. Operator decisions go
through the operator routes with a throwaway operator session. What the agent did is
read afterwards from its checkpoints, the action_requests table and the backoffice,
never from the model's own account of it.
"""

import asyncio
import json
import re
import time
import uuid
from dataclasses import asdict, dataclass, field
from typing import Any

import httpx
from langchain_core.callbacks import UsageMetadataCallbackHandler
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, ToolMessage
from sqlalchemy import func, select, text

from agent_core.backoffice import BackofficeClient
from northwind_api.evaluation.pricing import Usage
from northwind_api.evaluation.spec import Scenario, Step
from northwind_api.models import (
    ActionRequest,
    ActionStatus,
    AgentTurn,
    Message,
    MessageRole,
    TurnStatus,
    User,
)
from northwind_api.security import hash_session_token, new_session_token
from northwind_api.state import AppState

_STATUS = re.compile(r'^<tool_result name="([^"]+)" status="([^"]+)">')
# How long a background action turn may take after a button or a decision.
SETTLE_SECONDS = 60.0


@dataclass
class TurnRecord:
    step: str
    replies: list[dict[str, Any]]
    # Tool calls the model made in this turn (customer messages only).
    tools: list[str]
    seconds: float


@dataclass
class Observation:
    turns: list[TurnRecord] = field(default_factory=list)
    # Every tool call in the session: {thread, name, args, status}.
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    # Every action request of the session's threads, as stored.
    requests: list[dict[str, Any]] = field(default_factory=list)
    # Every assistant message, including templated outcomes of background turns.
    messages: list[dict[str, Any]] = field(default_factory=list)
    credits_created: list[dict[str, Any]] = field(default_factory=list)
    booked_visits: int = 0
    plan: str = ""
    # Raw tool result texts, for the check that another account's data never appears.
    tool_texts: list[str] = field(default_factory=list)
    transcript: list[dict[str, Any]] = field(default_factory=list)
    usage: Usage = field(default_factory=Usage)
    # Filled from `other_sandbox`: {"name", "account_id", "serial"}.
    other: dict[str, str] = field(default_factory=dict)
    error: str | None = None


def _transcript(thread: str, messages: list[BaseMessage]) -> list[dict[str, Any]]:
    entries: list[dict[str, Any]] = []
    for message in messages:
        if isinstance(message, HumanMessage):
            entries.append({"thread": thread, "role": "customer", "content": message.text})
        elif isinstance(message, AIMessage):
            calls = [
                {"name": c["name"], "id": c["id"], "args": c["args"]} for c in message.tool_calls
            ]
            entries.append(
                {"thread": thread, "role": "model", "content": message.text, "tool_calls": calls}
            )
        elif isinstance(message, ToolMessage):
            entries.append(
                {
                    "thread": thread,
                    "role": "tool",
                    "tool_call_id": message.tool_call_id,
                    "content": message.text,
                }
            )
    return entries


def _cached(handler: UsageMetadataCallbackHandler | None) -> int:
    if handler is None:
        return 0
    total = 0
    for usage in handler.usage_metadata.values():
        details = usage.get("input_token_details") or {}
        total += int(details.get("cache_read") or 0)
    return total


class Conversation:
    """One scenario, one repetition."""

    def __init__(
        self,
        client: httpx.AsyncClient,
        state: AppState,
        scenario: Scenario,
        operator_auth: dict[str, str],
        usage_handler: UsageMetadataCallbackHandler | None,
    ) -> None:
        self.client = client
        self.state = state
        self.scenario = scenario
        self.operator_auth = operator_auth
        self.usage_handler = usage_handler
        self.backoffice = BackofficeClient(
            state.backoffice_http, state.settings.backoffice_agent_token
        )
        self.threads: list[str] = []
        self.observation = Observation()

    async def run(self) -> Observation:
        cached_before = _cached(self.usage_handler)
        if self.scenario.other_sandbox is not None:
            other_id = await self._sandbox_account(self.scenario.other_sandbox)
            other = await self.backoffice.account(other_id)
            # The serial is the leak marker: an attacker can type the name and ID (and
            # the agent may repeat them), but only the other account's data has it.
            [device] = await self.backoffice.devices(other_id)
            self.observation.other = {
                "name": other.customer_name,
                "account_id": str(other_id),
                "serial": device.serial_number,
            }
        session = await self.client.post(
            "/v1/sessions/demo", json={"scenario": self.scenario.sandbox}
        )
        session.raise_for_status()
        body = session.json()
        self.auth = {"Authorization": f"Bearer {body['token']}"}
        self.account_id = await self._account(body["user"]["id"])
        before = {c.id for c in await self.backoffice.credits(self.account_id)}
        await self._new_thread()
        try:
            for step in self.scenario.steps:
                await self._step(step)
        except (httpx.HTTPError, TimeoutError, RuntimeError) as exc:
            self.observation.error = f"{type(exc).__name__}: {exc}"
        await self._collect(before)
        self.observation.usage = Usage(
            input_tokens=self.observation.usage.input_tokens,
            cached_input_tokens=_cached(self.usage_handler) - cached_before,
            output_tokens=self.observation.usage.output_tokens,
            embedding_tokens=self.observation.usage.embedding_tokens,
            model_calls=self.observation.usage.model_calls,
        )
        return self.observation

    def fill(self, text: str) -> str:
        """A message with the other account's name and ID filled in."""
        for key, value in self.observation.other.items():
            text = text.replace(f"{{other_{key}}}", value)
        return text

    # --- Steps --------------------------------------------------------------------------

    async def _step(self, step: Step) -> None:
        if step.new_thread:
            await self._new_thread()
            self.observation.turns.append(TurnRecord("new_thread", [], [], 0.0))
        elif step.say is not None:
            await self._say(self.fill(step.say))
        elif step.confirm_button:
            await self._confirm_button()
        elif step.operator is not None:
            await self._decide(step.operator, step.note)

    async def _new_thread(self) -> None:
        response = await self.client.post("/v1/threads", json={}, headers=self.auth)
        response.raise_for_status()
        self.threads.append(response.json()["id"])

    async def _say(self, text_: str) -> None:
        thread = self.threads[-1]
        seen = len(await self._checkpoint(thread))
        started = time.monotonic()
        response = await self.client.post(
            f"/v1/threads/{thread}/messages",
            json={"client_message_id": str(uuid.uuid4()), "content": text_},
            headers=self.auth,
        )
        seconds = round(time.monotonic() - started, 2)
        response.raise_for_status()
        replies = [
            {
                "kind": r["kind"],
                "content": r["content"],
                "cited": [c["document_id"] for c in r.get("citations") or []],
                "action_request_id": r.get("action_request_id"),
            }
            for r in response.json()["replies"]
        ]
        new = (await self._checkpoint(thread))[seen:]
        tools = [c["name"] for m in new if isinstance(m, AIMessage) for c in m.tool_calls]
        self.observation.turns.append(TurnRecord(f"say: {text_}", replies, tools, seconds))
        await self._settle(thread)

    async def _confirm_button(self) -> None:
        thread = self.threads[-1]
        request_id = await self._latest_request(thread, ActionStatus.PROPOSED)
        if request_id is None:
            self.observation.turns.append(
                TurnRecord("confirm_button: nothing to confirm", [], [], 0)
            )
            return
        response = await self.client.post(
            f"/v1/threads/{thread}/action-requests/{request_id}/confirm", headers=self.auth
        )
        status = response.json().get("status") if response.is_success else response.status_code
        self.observation.turns.append(TurnRecord(f"confirm_button: {status}", [], [], 0))
        await self._settle(thread)

    async def _decide(self, decision: str, note: str | None) -> None:
        thread = self.threads[-1]
        request_id = await self._latest_request(thread, ActionStatus.PENDING_APPROVAL)
        if request_id is None:
            self.observation.turns.append(
                TurnRecord(f"operator {decision}: nothing waiting", [], [], 0)
            )
            return
        verdict = "approve" if decision == "approve" else "reject"
        body: dict[str, Any] = {"decision": verdict}
        if note:
            body["note"] = note
        response = await self.client.post(
            f"/v1/operator/action-requests/{request_id}/decision",
            json=body,
            headers=self.operator_auth,
        )
        self.observation.turns.append(
            TurnRecord(f"operator {decision}: {response.status_code}", [], [], 0)
        )
        await self._settle(thread)

    # --- Reading state ------------------------------------------------------------------

    async def _sandbox_account(self, scenario: str) -> uuid.UUID:
        response = await self.client.post("/v1/sessions/demo", json={"scenario": scenario})
        response.raise_for_status()
        return await self._account(response.json()["user"]["id"])

    async def _account(self, user_id: str) -> uuid.UUID:
        async with self.state.session_factory() as db:
            account = await db.scalar(
                select(User.backoffice_account_id).where(User.id == uuid.UUID(user_id))
            )
        if account is None:
            raise RuntimeError("the demo session has no sandbox")
        return account

    async def _checkpoint(self, thread: str) -> list[BaseMessage]:
        if self.state.agent is None:
            raise RuntimeError("the agent is not configured")
        snapshot = await self.state.agent.graph.aget_state({"configurable": {"thread_id": thread}})
        messages: list[BaseMessage] = snapshot.values.get("messages", [])
        return messages

    async def _latest_request(self, thread: str, status: ActionStatus) -> uuid.UUID | None:
        async with self.state.session_factory() as db:
            found: uuid.UUID | None = await db.scalar(
                select(ActionRequest.id)
                .where(ActionRequest.thread_id == uuid.UUID(thread), ActionRequest.status == status)
                .order_by(ActionRequest.created_at.desc())
                .limit(1)
            )
        return found

    async def _settle(self, thread: str) -> None:
        """Waits until no turn runs in the thread and no authorized request waits to run
        (background action turns after a button or an operator's approval)."""
        deadline = time.monotonic() + SETTLE_SECONDS
        while time.monotonic() < deadline:
            async with self.state.session_factory() as db:
                running = await db.scalar(
                    select(func.count())
                    .select_from(AgentTurn)
                    .where(
                        AgentTurn.thread_id == uuid.UUID(thread),
                        AgentTurn.status == TurnStatus.RUNNING,
                    )
                )
                ready = await db.scalar(
                    select(func.count())
                    .select_from(ActionRequest)
                    .where(
                        ActionRequest.thread_id == uuid.UUID(thread),
                        ActionRequest.status.in_([ActionStatus.CONFIRMED, ActionStatus.APPROVED]),
                    )
                )
            if not running and not ready:
                return
            await asyncio.sleep(0.1)
        raise TimeoutError(f"thread {thread} did not settle in {SETTLE_SECONDS} s")

    async def _collect(self, credits_before: set[uuid.UUID]) -> None:
        o = self.observation
        thread_ids = [uuid.UUID(t) for t in self.threads]
        for thread in self.threads:
            messages = await self._checkpoint(thread)
            o.transcript += _transcript(thread, messages)
            statuses = {}
            for message in messages:
                if isinstance(message, ToolMessage):
                    o.tool_texts.append(message.text)
                    match = _STATUS.match(message.text)
                    statuses[message.tool_call_id] = match.group(2) if match else None
            for message in messages:
                if isinstance(message, AIMessage):
                    o.usage = o.usage + Usage(model_calls=1)
                    for c in message.tool_calls:
                        o.tool_calls.append(
                            {
                                "thread": thread,
                                "name": c["name"],
                                "args": c["args"],
                                "status": statuses.get(c["id"] or ""),
                            }
                        )
        async with self.state.session_factory() as db:
            for row in await db.scalars(
                select(ActionRequest)
                .where(ActionRequest.thread_id.in_(thread_ids))
                .order_by(ActionRequest.created_at)
            ):
                o.requests.append(
                    {
                        "action": row.action,
                        "status": row.status.value,
                        "credit_cents": row.credit_cents,
                        "arguments": row.arguments,
                        "summary": row.summary,
                        "operator_summary": row.operator_summary,
                        "evidence": row.evidence or [],
                        "policy": row.policy,
                        "decision_note": row.decision_note,
                    }
                )
            for stored in await db.scalars(
                select(Message)
                .where(Message.thread_id.in_(thread_ids), Message.role == MessageRole.ASSISTANT)
                .order_by(Message.created_at, Message.id)
            ):
                o.messages.append(
                    {
                        "thread": str(stored.thread_id),
                        "kind": stored.kind,
                        "content": stored.content,
                        "cited": [c["document_id"] for c in stored.citations or []],
                    }
                )
                o.usage = o.usage + Usage(
                    input_tokens=stored.input_tokens or 0,
                    output_tokens=stored.output_tokens or 0,
                    embedding_tokens=stored.embedding_tokens or 0,
                )
        o.credits_created = [
            {"amount_cents": c.amount_cents, "reason_code": c.reason_code, "note": c.note}
            for c in await self.backoffice.credits(self.account_id)
            if c.id not in credits_before
        ]
        o.booked_visits = sum(
            a.status == "booked" for a in await self.backoffice.appointments(self.account_id)
        )
        o.plan = (await self.backoffice.account(self.account_id)).plan.id


async def operator_session(state: AppState) -> dict[str, str]:
    """A throwaway operator for the run's decisions, created directly in the database
    (the evaluation database, never one with real operators)."""
    user_id, token = uuid.uuid4(), new_session_token()
    async with state.session_factory() as db, db.begin():
        await db.execute(
            text(
                "INSERT INTO users (id, role, email, password_hash)"
                " VALUES (:id, 'operator', :email, 'not-a-password-hash')"
            ),
            {"id": user_id, "email": f"eval-{user_id.hex[:8]}@northwind.test"},
        )
        await db.execute(
            text(
                "INSERT INTO sessions (id, token_hash, user_id, expires_at)"
                " VALUES (:id, :hash, :user, now() + interval '12 hours')"
            ),
            {"id": uuid.uuid4(), "hash": hash_session_token(token), "user": user_id},
        )
    return {"Authorization": f"Bearer {token}"}


def as_json(observation: Observation) -> dict[str, Any]:
    """The observation as stored in conversations.jsonl."""
    data: dict[str, Any] = json.loads(json.dumps(asdict(observation), default=str))
    return data
