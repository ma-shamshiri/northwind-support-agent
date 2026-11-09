# ADR 0006: Action requests, customer confirmation and operator approval

- Status: Accepted
- Date: 2026-11-09
- Decisions: 2 (amended: where the interrupt lives), 33 (action requests), 34 (split-credit rule), 35 (outcome messages and expiry) in [implementation-plan.md](../implementation-plan.md); builds on [ADR 0002](0002-backoffice-boundary-and-idempotency-contract.md) (idempotent writes), [ADR 0004](0004-agent-orchestration-and-tool-safety.md) (graph, policy gate) and [ADR 0005](0005-streaming-and-turn-leases.md) (turns, leases)
- Evidence: tests in `services/api/tests/integration/test_api_actions.py`, `test_api_confirmations.py`, `test_api_action_turns.py`, `test_api_operator.py`, `packages/agent_core/tests/agent_integration/test_agent_core_actions_live.py`, `test_agent_core_graph_live.py`, `test_agent_core_crash_resume.py`; `frontend/e2e/chat.spec.ts`; [the real-model run](../../results/milestone-b/2026-11-09-real-model-confirmation-flows.md)

## Context

Until milestone B the agent wrote as soon as the model asked: a booking went through without offering slots or asking, and a credit above $10 was refused with a reply claiming "I've passed the request to a colleague" when nothing was passed anywhere. Milestone B makes every write with consequences a workflow:

- The customer confirms it first, and nothing inside the turn that proposed it (a document, a tool result, an injected instruction) may confirm on the customer's behalf.
- An operator approves it when policy requires (credits above $10, split credits, downgrades). The decision may come hours later, possibly in another process.
- It never runs twice, survives restarts, and the customer is told what actually happened.

ADR 0004 planned the approval as a LangGraph interrupt in the conversation graph's `policy_gate` node. LangGraph 1.2.20's documentation (read through Context7, 2026-11-09) settles how resuming works: `Command(resume=value)` makes `interrupt()` return the value and re-runs the interrupted node from its start; plain input on a thread with a pending interrupt starts the graph from START instead of resuming it ("Choose how to continue a thread").

## Options considered

**Where the interrupt lives**

1. **In the conversation graph** (ADR 0004's plan). A conversation does not stop while a request waits: every customer message in the meantime would have to be routed into `Command(resume=...)` and back into the interrupt, or the interrupt is lost. Two requests waiting at once have no clean shape.
2. **One small graph per request (chosen).** Thread `action:<request_id>` on the same checkpointer: `await_confirmation` (only `interrupt()`), `await_approval` (only `interrupt()`), `execute`. The conversation stays free.
3. **No interrupts.** A Postgres state machine and request-scoped keys are enough for safety, but give up LangGraph's pause and resume, which ADR 0004 chose LangGraph for.

**Which credits count together** (the knowledge base: split credits "for the same problem" count as one, and nothing links a credit to a problem)

1. **The whole account, 7 days (chosen):** credits issued in the window (the backoffice's history) plus requests confirmed and not yet run. A manipulated model cannot split a credit by giving parts different reasons.
2. The whole account, 30 days: matches the backoffice's rolling limit, but turns the $10 the agent may grant into a monthly allowance.
3. The same reason code, 7 days: keeps the plan's "unrelated problems do not combine", but the reason is the model's choice.

**Who writes the outcome message** after a decision outside a customer turn: templates filled from the stored request (chosen: true by construction, free, deterministic), or a model call per decision (natural, but costs tokens and can say what did not happen, which is the finding being fixed).

**Expiry:** 30 minutes for the customer's confirmation and 24 hours for an operator (chosen; the knowledge base promises a review, not a time); alternatives were 2 hours (the demo session's lifetime) and 8 hours (an operator shift).

## Decision

**Action requests** (`services/api` `actions.py`, `action_service.py`). The policy gate turns `book_appointment`, `reschedule_appointment`, `cancel_appointment`, `issue_credit` and `change_plan` into a row in `action_requests` with the validated arguments, a summary written by code from backoffice data in the account's time zone, and the static policy rule; nothing runs. States: proposed, confirmed, pending_approval, approved, rejected, cancelled, expired, executed, failed. Every transition is one conditional `UPDATE ... WHERE status = :expected`, with its audit row in the same transaction; one `proposed` request per thread; the same tool call proposes the same request. A booking may only name a slot shown in an earlier turn.

**Confirmation.** By message: `confirm_action` as the turn's first step, refused when it comes from the turn that proposed the request (API) or after any tool result in the turn (gate). By button: a customer-only, owner-only route, valid once the proposing turn has finished. A repeated confirmation continues what was authorized and authorizes nothing new.

**Policy at confirmation**, under `pg_advisory_xact_lock` on the account: the static rule (amount above $10, downgrade), or the split-credit sum above $10; an unreadable credit history sends the request to an operator. The decision and totals are stored for the operator.

**Execution.** `agent_core.actions.ActionRunner.advance` reads the request's recorded status and resumes its graph to match, re-runs an interrupted `execute`, or reports the finished result; the API records `executed` or `failed`. The key is `uuid5(namespace, "action:<request_id>")`. A message confirmation runs the action in that customer turn; the button and operator approvals run it in an **action turn**: an `agent_turns` row with `trigger = 'action'` and the leases, takeover and fencing of ADR 0005, started when the thread has no running turn (otherwise when that turn ends).

**Messages and live updates.** Outcomes reach the customer as templated messages linked to the request; `finalize` makes the reply's kind match what happened in the turn. A thread event stream (`GET /v1/threads/{id}/events`) announces background turns and decisions; the chat reloads on each.

**Operators.** `/v1/operator/action-requests` (queue, record with the conversation, the agent's tool calls from the checkpoint and the audit log; decision), operator role only. The console in the frontend uses these routes.

**Audit log.** `audit_events`: append-only, enforced by a trigger that refuses `UPDATE` and `DELETE`.

## Evidence

Mutation checks (2026-11-09; each restored afterwards; `uv run pytest services/api packages/agent_core` or the named files):

| Protection broken on purpose | Tests that fail |
|---|---|
| Writes run in the conversation's tools node again (no customer confirmation) | 14 |
| The API accepts a confirmation from the proposing turn | 1 |
| A decision without the status condition (a second decision wins too) | 2 |
| The split-credit sum left out (other credits counted as 0) | 4 |
| The request ID left out of the action key | 1: two separate identical requests make one credit |
| No account lock at confirmation | 1, once the test's slow read sat between the sum and the commit; with the delay first it passed, and the reads were reordered |
| Operator routes open to customers | 1 |

Live runs, 2026-11-09, local Compose:

- **Restart while waiting for approval** (scripted demo mode): a $25 credit proposed and confirmed with the button (`pending_approval`); the API killed with `kill -9`; after the restart the request was still in the queue; one approval made it `executed` and a second got 409; audit: proposed (agent), confirmed (customer), approval_requested (system), approved (operator), executed (agent); the backoffice held one credit of 2,500 cents.
- **Booking** (scripted demo mode): two slots offered as "Tuesday, November 10, 8 a.m. to noon" and "1 p.m. to 5 p.m.", the first chosen, a proposal, "yes", booked.
- **Browser** (`SCREENSHOTS=1 pnpm e2e`, 2 tests passed in 22 s): a credit confirmed with the button, approved in the console in a second browser context, shown as done in the chat without a reload. Screenshots in `docs/screenshots/` (`confirmation`, `colleague-review`, `console-queue`, `console-request`, `credit-applied`).
- **Real model** (`gpt-6.1-sol`, approved run): the credit and booking flows behaved as above; 5 model turns, 45,023 input and 883 output tokens, $0.0989 ([results](../../results/milestone-b/2026-11-09-real-model-confirmation-flows.md)).

The live check also found a defect older than this milestone: redis-py 8 defaults to a 5-second socket timeout, so blocking `XREAD` calls of up to 7.5 seconds ended with `TimeoutError`. Turn readers had silently fallen back to Postgres since milestone A; the new thread stream closed. The API's Redis client now sets a 30-second timeout, and a test keeps it above the longest blocking read.

## Consequences

- Nothing with consequences runs on the model's word alone, and the guarantees are in code and tested by breaking them. The conversation graph no longer sends any backoffice write.
- Exactly-once comes from the request ID and the backoffice, not from the checkpoint's durability; ADR 0004's durability mutation check applied to the tools node, which no longer writes.
- A confirmation costs the customer one more message or press. Without a real model the scripted demo plays both sides.
- **Known gaps.** Without a worker (milestone D), an authorized request whose thread was busy runs when the thread's turn ends, when its conversation is open, or when an operator opens it; overdue requests expire when read or by the CLI command. A demo session lasts 2 hours and an approval may take 24, so a demo customer may never see a late outcome. The console has no handoff queue: handoffs are recorded, not routed. The operator queue polls every 10 seconds. The prompt-injection surface of a confirmation by message is the customer's own message; documents and tool results cannot confirm.
- The plan's acceptance line "credits for unrelated problems do not combine" is replaced by "credits outside the 7-day window do not combine" (decision 34).
