# ADR 0002: Backoffice as a separate service with an idempotent write contract

- Status: Accepted
- Date: 2026-11-09
- Decisions: 27 (backoffice boundary), 28 (fault rule store) in [implementation-plan.md](../implementation-plan.md)

## Context

The agent (from milestone 5) answers account and billing questions and makes changes: it books and reschedules technician visits, issues service credits and changes plans. In a real provider these systems belong to other teams, sit behind their own APIs, fail independently and are reached over a network. The project has to show that the agent behaves correctly against such a dependency, including when it is slow, fails, or loses a response after doing the work.

Two risks shape the design:

- **Duplicate side effects.** A client that times out cannot know whether its write happened. If retrying can repeat the write, a timeout turns one $10 credit into two. Human approval (milestone 7) makes this worse: an approved write may be sent hours after it was first requested, possibly more than once.
- **A manipulated or buggy agent.** The agent's approval policy (for example "credits over $10 need a human") runs in the same process as a language model that reads customer text. A prompt injection or a bug could make it skip its own checks.

## Options considered

1. **Tables in the API's database, called as functions.** Simplest, but there is no network boundary to fail, no contract to keep stable, and nothing stops API code from reading or changing business data directly.
2. **A separate service sharing the API's database.** A network boundary, but the shared schema couples both services: either can bypass the other's rules with a query.
3. **A separate service with its own database (chosen).** The backoffice owns `northwind_backoffice`; the API reaches it only through its HTTP API with a service token. This costs a second app, migration history and test setup, plus some duplicated code (settings, error format), accepted instead of a premature shared package.

For idempotency:

1. **No keys; make every write naturally idempotent.** Works for "set plan to X", not for "add a $10 credit".
2. **Keys stored in Redis with a TTL.** Fast, but the key and the side effect live in different stores: a crash between them either loses the key (duplicate on retry) or keeps a key for a write that never happened.
3. **Keys in the same Postgres transaction as the side effect (chosen).**

## Decision

**Boundary.** `services/backoffice` is its own FastAPI service with its own settings (`BACKOFFICE_*`), database and Alembic history. Every `/v1` route needs a bearer service token: the agent token opens only the business routes, the admin token only `/v1/admin` (sandboxes, reset, faults). (Amended in M5: a third, provisioner token opens only the scenario and sandbox routes, so the API can provision demo sandboxes without holding the admin token. See ADR 0004.) Tokens are compared in constant time. The contract is versioned under `/v1` and committed as `services/backoffice/openapi.json`; a test fails when the live schema differs, so contract changes are always visible in review. Every account route takes the account ID in the path; from M5 the API fills it from the authenticated session, never from model output.

**Idempotency contract.** Every agent write requires an `Idempotency-Key` header, scoped per account and endpoint and kept at least 7 days, which covers an approval that waits hours or a weekend. One transaction per write:

1. Lock the account row (`FOR NO KEY UPDATE`), serializing writes per account.
2. Claim the key with `INSERT ... ON CONFLICT DO NOTHING`, storing a SHA-256 hash of the canonical request. This is the milestone 2 pattern (unique key, insert that does nothing on conflict) applied to a general key table.
3. Check the hard limits, perform the side effect, store the response on the key row, commit.

The same key with the same request returns the stored response (`Idempotent-Replayed: true`); with a different request, 409. Two identical concurrent requests produce one side effect and the same response. Only successes are stored: a rejection rolls back the claim with everything else, so the key stays free and nothing is recorded for a write that did not happen.

**Defense in depth.** The agent's policy decides what needs a human; the backoffice enforces hard limits that hold whatever the caller sends: at most $50 per credit, $100 per account in any 30 days, no credit above an invoice's total, no writes on a cancelled account, no booking within 2 hours or in the past, one booked visit per account, one plan change per 30 days. The values are configuration and sit well above the agent's policy, so they only stop requests the agent should never have made. Slot capacity and "a credit belongs to its own account's invoice" are database constraints, not only code.

**Fault injection.** Rules (latency, error, hang, commit-then-fail; by count or by seeded rate) live in Redis so that every replica applies the same rules and "fail the next request" means the next request to any replica. Off unless `BACKOFFICE_FAULT_INJECTION_ENABLED=true`; when off, no fault code is mounted. Postgres was rejected as the store because load tests would add a query per request to the database under test; process memory because rules would differ per replica.

## Consequences

- The agent's tools (M5) get a stable, typed, versioned API, and the M10 reliability work can prove exactly-once writes end to end with commit-then-fail.
- A retried write is safe only with the same key. Clients must generate the key once per logical write and persist it with the pending action (for example with an approval in M7).
- Because rejections are not stored, a client must not retry a 4xx automatically: a retry is re-evaluated and may give a different answer later. The M10 retry policy retries only timeouts and 5xx.
- Idempotency keys and sandbox accounts accumulate until the M10 cleanup job exists.
- Duplicated settings and error-handling code between the API and the backoffice is a known cost, to be revisited if a third service needs it.
- Replayed bodies are the same JSON value as the original, but key order may differ (stored as JSONB).
