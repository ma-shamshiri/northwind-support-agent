# ADR 0005: Streaming the structured reply, resumable turn streams and turn leases

- Status: Accepted
- Date: 2026-11-09
- Decisions: 31 (streaming the reply), 32 (turn ownership) in [implementation-plan.md](../implementation-plan.md); builds on [ADR 0001](0001-session-tokens-and-cross-origin-auth.md) (bearer tokens, fetch-based SSE) and [ADR 0004](0004-agent-orchestration-and-tool-safety.md) (graph, checkpoints, idempotency keys)
- Evidence: tests in `packages/agent_core/tests/agent_unit/test_agent_core_streaming.py`, `services/api/tests/integration/test_api_streaming.py`, `test_api_turn_leases.py`; live runs below

## Context

From milestone A customers chat in a browser and see the reply as it is written. Three problems follow from the M5 design:

- **The reply is a tool call.** The agent ends every turn with `respond(reply, kind, citations)`, so the text arrives as partial JSON arguments of a tool call, and kind and citations are validated only at the end (`finalize`).
- **Connections drop.** Phones change networks, users reload, servers restart. A turn must not depend on the HTTP connection that started it, and a client must be able to continue where it stopped.
- **Processes die.** In M5 a turn whose process died stayed `running` until its deadline plus 30 seconds and then got an apology; nobody finished it. Taking a turn over is only safe if two processes can never run it at once and its writes never happen twice.

## Options considered

**Streaming the structured reply**

1. **Extract `reply` from the streamed `respond` arguments (chosen).** The model call is streamed; after each chunk the arguments so far are re-parsed with `parse_partial_json` (langchain-core), and text that extends what was already sent is emitted. Kind and citations are not streamed. Nothing about the prompt, the tools or the policy gate changes.
2. **Reply as plain text, structure afterwards** (a second call or tool for kind and citations). Changes the tool protocol the M5 smoke run validated, weakens the forced reply on the last call, and costs an extra model call per turn.
3. **Send the finished reply in pieces.** Simple and safe, but not streaming.

**Ownership of a running turn**

1. **A lease in the turn row, renewed by a heartbeat, taken over atomically after it expires (chosen).** Postgres already holds the turn row and is the source of truth; one `UPDATE ... WHERE lease_expires_at < now()` decides between competing processes.
2. **A Redis lock.** Faster, but Redis holds nothing irreplaceable by design (plan, section 2), and a lost Redis would silently allow two runners.
3. **Keep M5's rule** (apology after the deadline, no takeover). Leaves the customer without the outcome of an action that may have happened.

## Decision

**Reply text.** `agent_core.events.ReplyStream` turns the growing `respond` arguments into deltas. It never sends text that does not extend what was sent; a split escape sequence or half of a surrogate pair waits for the next chunk. Plain-text answers (a model ignoring the forced tool call) are not streamed, because whether they become the reply is known only at the end. The streamed text is a draft: `turn.completed` carries the stored messages, which replace it, so an invalid reply that streamed is replaced by the apology.

**Events.** One Server-Sent Events stream per turn, read by the browser through `fetch` (ADR 0001). Types: `turn.started`, `tool.activity` (a fixed customer-safe label per tool), `reply.delta`, `reply.citations`, `turn.restarted`, `turn.completed`, `error`; every event carries `turn_id` and `attempt`. The event ID is the Redis stream entry ID.

**Turns detached from requests.** A runner task owns each turn; the request that started it, a retry of the same message (`Accept: text/event-stream`) and `GET /v1/threads/{id}/turns/{turn_id}/events` only read its events. Reads apply the thread visibility rule: another customer's turn is 404, operators may read.

**Resume.** Events are buffered in a Redis stream (`turn-events:<turn_id>`, at most 5,000 entries, expiry renewed per event, two minutes after the end). `Last-Event-ID` continues after that entry. A missing buffer, or one whose start is gone, falls back to Postgres: the reader waits for the turn to finish and sends one `turn.completed` from the stored messages.

**Leases.** `agent_turns` gains `lease_owner`, `lease_expires_at` and `attempt` (migration 0005), all compared with the database clock.

- The first lease is taken in the transaction that stores the message.
- A heartbeat renews it every third of `TURN_LEASE_SECONDS` (15). A process that cannot renew for half the lease time stops the turn itself, so it has stopped before anyone can take over.
- A request about a running turn with an expired lease takes it over in one `UPDATE`, as attempt + 1, and publishes `turn.restarted`; readers keep trying while they wait, so a client that reconnected before the lease ran out is not left waiting. The new attempt continues the checkpointed run of that message (its `HumanMessage` carries the API message ID), stores the outcome of a run that had already finished, or starts it.
- Only the current attempt can store the outcome (the final `UPDATE` matches `attempt`), and every write first checks that the lease is still held (`AgentContext.before_write`). A write that had already been sent is resent with the same idempotency key and replayed by the backoffice.
- After three attempts, or three turn timeouts after the start, the turn ends with the apology instead.

**Shutdown.** Uvicorn stops accepting connections and waits for open responses (`--timeout-graceful-shutdown`); the lifespan then refuses new turns (503 `shutting_down`), waits `SHUTDOWN_GRACE_SECONDS` (20) for running ones, stops the rest and releases their leases so another process takes them over at once.

## Evidence

Mutation checks (2026-11-09, `uv run pytest services/api packages/agent_core`), each restored afterwards:

| Protection broken on purpose | Tests that fail |
|---|---|
| The events lookup without the visibility filter | 1 (another customer reads the stream) |
| The events lookup without the thread/turn pairing | 1 |
| Takeover without `lease_expires_at < now()` | 2 (a live lease taken over; eight concurrent takers all win) |
| The final store without the attempt fence | 1 (a late old attempt stores a second reply) |
| No lease check before writes | 1 |
| Fresh idempotency keys on resume | 1: the process-kill takeover test, with two credits instead of one |
| A waiting reader that never retries the takeover | 1: the process-kill test, reconnecting before expiry, times out |

Live runs on 2026-11-09, local Compose, API in scripted demo mode unless stated:

- `curl -N` stream of 126 events; a reconnect with the 10th event's ID received exactly the 116 events after it; text before plus text after equalled the stored reply (0 characters missing or repeated). A second run cut the connection after 1.5 seconds, mid-reply (32 events, no terminal event), and reconnected while the turn ran: 94 more events, no repeated ID, the same text as stored.
- `kill -9` of the API while a booking turn streamed its reply (7 events received). After the restart the reconnecting client got `turn.restarted` (attempt 2) and the complete reply; the turn row ended `completed` at attempt 2, with one booked appointment and one idempotency record in the backoffice.
- Real model (`gpt-6.1-sol`, approved run): one `evening_disconnects` turn in the browser checked outages and the connection history, searched the help center, streamed the reply in 108 `reply.delta` events and cited 2 sections; 8,752 input and 232 output tokens, about $0.0198 at the prices in ADR 0004; 12.5 seconds.

## Consequences

- Streaming changed nothing in the agent's safety properties: the graph, the gate and `finalize` are the same, and the M5 tests pass unchanged on the streaming path.
- A draft can differ from the stored reply (invalid reply, takeover); the client must treat `turn.completed` as the record. The frontend does.
- Every turn now costs Redis writes per text delta (about one per token). At this scale that is negligible; if it is not later, deltas can be batched per 50 ms without changing the protocol.
- A takeover repeats the agent step that was interrupted, so a real model writes a new reply (`turn.restarted` tells the client to discard the draft) and its tokens are spent twice.
- Takeover happens only when a request concerns the turn. A turn nobody asks about stays `running` until the next message of its thread; a background sweeper belongs with the worker (milestone D).
- Each open event stream holds a connection and a Redis read. Limits on open streams per session belong with the rate limits of milestone D.
