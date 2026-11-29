# Architecture

What exists now, how a request moves through it, and what is planned. The target design and the reasons behind it are in [implementation-plan.md](implementation-plan.md); this document describes the code as built.

## Components

| Component | Status | Role |
|---|---|---|
| `services/api` | Exists (M2, agent turns M5, streaming A, action requests B) | FastAPI service: health and readiness, sessions with a backoffice sandbox per demo session, threads, and messages that each run one agent turn in the background, streamed as Server-Sent Events, with turn leases for takeover; action requests with customer confirmation, operator approval and an audit log; operator-only routes; voice calls with scoped grants (milestone E). |
| PostgreSQL 18 + pgvector | Exists (local Compose, CI service, local cluster F) | Durable record: users, sessions, threads, messages, turns and their leases, action requests and their audit log; knowledge documents, chunks and embeddings. |
| Redis 8 | Exists (local Compose, CI service, local cluster F) | API: turn event buffers for resumable streams and thread event streams (disposable), rate-limit buckets, token budgets and the spending counter. Worker: job streams and their consumer groups (rebuilt from the outbox if lost). Backoffice: fault-injection rules, only when enabled. |
| `packages/agent_core` | Exists (M5, action graph B) | LangGraph agent graph and one small action graph per action request, with the Postgres checkpointer; typed backoffice client, tools, identity injection, policy (see [Agent core](#agent-core)). [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md), [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md) |
| `packages/knowledge` | Exists (M4) | Knowledge base loading and consistency check, chunking, embeddings, incremental ingestion, keyword, vector and hybrid retrieval. No HTTP code. |
| `services/backoffice` | Exists (M3) | Simulated business systems behind a service-token API: reads, idempotent writes with hard limits, sandbox scenarios, fault injection. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) |
| `services/worker` | Exists (milestone D) | The outbox relay, Redis Streams consumers (customer notifications), and periodic jobs: expiry, the turn sweeper, retention (see [Worker](#worker)). Ingestion and online evaluation still run as commands. |
| `packages/observability` | Exists (milestone D) | Telemetry setup, redacted JSON logs and every metric, shared by all services (see [Observability](#observability)). [ADR 0008](adr/0008-observability-and-reliability.md) |
| Observability stack | Exists (milestone D, local Compose profile `observability`; local cluster F) | OpenTelemetry Collector, Tempo, Prometheus with alert rules, Grafana with dashboards, all from files in `deploy/observability/`. |
| `services/voice` | Exists (milestone E) | LiveKit Agents worker: hears the customer, posts their words to the API with the call's voice grant, speaks the streamed reply, and reports what was heard (see [Voice](#voice)). [ADR 0009](adr/0009-voice-channel.md) |
| LiveKit server | Exists (milestone E, local Compose profile `voice`; local cluster F) | WebRTC rooms for voice calls, `livekit/livekit-server` v1.13.11 on loopback ports, keys from `.env`. |
| `frontend` | Exists (customer view A, operator console B) | Next.js and TypeScript: landing page, streaming chat with confirmation cards and voice, operator console, redesigned in milestone G (see [Frontend](#frontend)). |
| Container images | Exists (milestone F) | One per service, multi-stage, pinned by digest, non-root, built and scanned in CI (see [Deployment](#deployment)). |
| Local Kubernetes | Exists (milestone F) | k3d cluster, Kustomize base and overlays `local`, `local-loadtest`, `cloud` (never applied) in `deploy/k8s/`. [ADR 0010](adr/0010-deployment-and-cloud-plan.md) |

## API service

`northwind_api.main.create_app` builds the app. Its lifespan creates one SQLAlchemy async engine (connection pool, psycopg 3 driver), one Redis client and one HTTP client for the backoffice (one connection pool, whichever token a request carries) at startup, shares them through `app.state`, and closes them at shutdown. Configuration is `northwind_api.config.Settings`, read from the environment and `.env` and validated before the app starts. Secrets are `SecretStr` and never appear in reprs, logs or validation errors.

Every error response has one shape, produced by the handlers in `northwind_api.errors`:

```json
{"error": {"code": "not_found", "message": "Not Found", "details": null}}
```

`details` is set for validation errors and for `turn_in_progress` (`[{"turn_id": ...}]`, so a client can follow the running turn). For validation errors it lists the location, message and type of each problem without echoing the submitted value. Unhandled exceptions return a generic 500 and log the exception type, method and path; request headers and query strings are not logged. The engine uses `hide_parameters=True`, so SQL error messages do not contain bound values.

## Backoffice service

`northwind_backoffice.main.create_app` builds a separate FastAPI app (port 8001 locally) with its own settings (`BACKOFFICE_*`), error handlers and database engine. It reuses no code from the API: the error envelope and readiness runner are duplicated on purpose, so each service owns its contract (a shared package may come later if duplication grows).

Callers are other services, so authentication uses three static bearer tokens with separate scopes (`northwind_backoffice.auth`):

| Scope | Token | Routes | Held by |
|---|---|---|---|
| agent | `BACKOFFICE_AGENT_TOKEN` | `/v1/...` business routes used by the agent's tools | API |
| provisioner | `BACKOFFICE_PROVISIONER_TOKEN` | `/v1/admin/scenarios` and `/v1/admin/sandboxes` only | API (demo sessions) |
| admin | `BACKOFFICE_ADMIN_TOKEN` | all of `/v1/admin/...`: sandboxes, reset, fault injection | the developer, never a service |

Least privilege: the API can create and delete sandboxes for demo sessions, but a leaked API token can neither wipe all data nor switch faults. A missing or unknown token returns 401; a valid token without the route's scope returns 403. The presented token and all three configured tokens are hashed with SHA-256 and compared with `hmac.compare_digest`, always against all three, so response timing reveals neither the token nor which one matched. The settings reject any two equal tokens. Tokens are `SecretStr` settings and never logged. `/healthz` and `/readyz` need no token; readiness checks Postgres.

### Backoffice routes

Agent scope (all reads take the account ID in the path; in M5 the API will always take it from the authenticated session, never from model output):

| Route | Name | Returns |
|---|---|---|
| `GET /v1/plans` | `plans.list` | Plan catalogue |
| `GET /v1/accounts/{id}` | `accounts.get` | Customer name, status, plan, service area |
| `GET /v1/accounts/{id}/devices` | `devices.list` | Modems |
| `GET /v1/accounts/{id}/devices/{device_id}/connection-events` | `devices.events` | Connect and disconnect events, oldest first; `since` defaults to 7 days ago, at most 30 |
| `GET /v1/accounts/{id}/outages` | `outages.list` | Outages in the account's own area: unresolved, or resolved in the last 7 days |
| `GET /v1/accounts/{id}/appointment-slots` | `appointments.slots` | Slots with a free seat, starting after the booking lead time and within `days` (default 14) |
| `GET /v1/accounts/{id}/appointments` | `appointments.list` | Appointments with their visit window |
| `GET /v1/accounts/{id}/invoices` | `invoices.list` | Invoices with lines and computed totals |
| `GET /v1/accounts/{id}/credits` | `credits.list` | Credits issued |

Writes (agent scope, each requires an `Idempotency-Key` header):

| Route | Name | Success |
|---|---|---|
| `POST /v1/accounts/{id}/appointments` `{slot_id, reason}` | `appointments.book` | 201 appointment |
| `POST /v1/accounts/{id}/appointments/{appointment_id}/reschedule` `{slot_id}` | `appointments.reschedule` | 200 appointment |
| `POST /v1/accounts/{id}/appointments/{appointment_id}/cancel` (no body) | `appointments.cancel` | 200 appointment |
| `POST /v1/accounts/{id}/credits` `{amount_cents, invoice_id?, reason_code, note}` | `credits.issue` | 201 credit; no `invoice_id` means the current billing period (milestone C) |
| `POST /v1/accounts/{id}/plan-changes` `{to_plan_id}` | `plans.change` | 201 plan change, effective immediately |

Request bodies reject unknown fields; `amount_cents` must be a positive JSON integer (`10.5` and `"1000"` are rejected).

Admin or provisioner scope: `GET /v1/admin/scenarios`, `POST /v1/admin/sandboxes`, `DELETE /v1/admin/sandboxes/{account_id}`. Admin scope only: `POST /v1/admin/reset`, which is mounted only when `BACKOFFICE_ADMIN_RESET_ENABLED=true`, and the fault-injection routes.

An unknown account returns 404 `account_not_found`. A device belonging to another account returns 404 like a missing one, because every query below an account filters by that account in SQL. Responses never expose the scenario name, so the agent sees a customer, not a test fixture. Route names are stable identifiers; fault-injection rules target them.

### Idempotent writes

The caller picks an `Idempotency-Key` per logical write (a UUID is recommended; 1-255 printable ASCII characters) and reuses it on every retry. Keys are scoped per account and endpoint and are kept at least 7 days, long enough for a human approval that waits hours. Missing key: 400 `idempotency_key_missing`; malformed: 400 `idempotency_key_invalid`.

Each write is one transaction (`northwind_backoffice.idempotency.run_idempotent`):

1. Lock the account row (`SELECT ... FOR NO KEY UPDATE`). Writes for one account run one at a time, so no two requests can both pass a limit such as the rolling credit total. This lock mode does not conflict with the `KEY SHARE` locks that foreign-key inserts take, so it cannot deadlock with them.
2. Claim the key: `INSERT ... ON CONFLICT DO NOTHING` into `idempotency_keys` with a SHA-256 hash of the request (route name, path parameters and the validated body in canonical JSON, so key order, whitespace and omitted defaults do not matter).
3. Claimed: check the business rules, apply the side effect, store the response status and body on the key row, commit. The claim, the side effect and the stored response commit together or not at all.
4. Not claimed: the same hash returns the stored response, with the header `Idempotent-Replayed: true`; a different hash returns 409 `idempotency_key_reused`.

Two identical requests racing: the second waits on the first's lock, then finds the committed key and returns the stored response. One side effect, the same response. The stored body is the same JSON value, though its key order may differ (it is kept as JSONB).

Only successful responses are stored. A business-rule rejection or an unexpected error rolls back everything, including the claim: nothing happened, so the key stays free and a retry is evaluated again (for example after the rolling credit window has moved). Consequently a client must not retry a 4xx automatically: it would get the same rejection, or, if circumstances changed, a different outcome. Retrying is safe for timeouts and 5xx, which is exactly what keys are for.

Tests force each race: transaction A pauses inside the real runner holding its locks, request B goes through the app and must be seen waiting on a lock (`pg_stat_activity`), then A commits. A mutation check confirmed the tests catch regressions (2026-11-09): committing the claim separately from the side effect failed 5 tests; removing both the slot lock and the seat index failed 2.

### Business limits

The backoffice enforces hard limits on every write, whatever the caller sends. They are set well above the agent's own approval policy (M5-M7), so they only stop requests the agent should never have made, for example after a prompt injection or a bug.

| Rule | Error | Status |
|---|---|---|
| Single credit above `BACKOFFICE_MAX_SINGLE_CREDIT_CENTS` (default 5000) | `credit_exceeds_single_limit` | 422 |
| Credits in the last 30 days plus this one above `BACKOFFICE_MAX_CREDIT_CENTS_PER_30_DAYS` (default 10000) | `credit_exceeds_rolling_limit` | 422 |
| Credits on an invoice above its total | `credit_exceeds_invoice_total` | 422 |
| Credits for the current period (no `invoice_id`) above one month of the plan's price | `credit_exceeds_monthly_price` | 422 |
| Credit, booking, reschedule or plan change on a cancelled account | `account_cancelled` | 422 |
| Slot starting less than `BACKOFFICE_MIN_BOOKING_LEAD_MINUTES` (default 120) from now, including the past | `slot_too_soon` | 422 |
| Reschedule to the current slot | `slot_unchanged` | 422 |
| Plan change to the current plan | `plan_unchanged` | 422 |
| Second plan change within `BACKOFFICE_PLAN_CHANGE_COOLDOWN_DAYS` (default 30) | `plan_change_cooldown` | 422 |
| Slot has no free seat | `slot_full` | 409 |
| Account already has a booked appointment | `appointment_already_booked` | 409 |
| Reschedule or cancel of an appointment that is not booked or has started | `appointment_not_modifiable` | 409 |
| Unknown or other account's slot, appointment, invoice, plan | `slot_not_found`, `appointment_not_found`, `invoice_not_found`, `plan_not_found` | 404 |

Booking also locks the slot row, so concurrent bookings of one slot take turns; the seat constraints remain the backstop.

### Fault injection

Off unless `BACKOFFICE_FAULT_INJECTION_ENABLED=true`. When off, the control routes are not mounted (404), no request runs the fault hook, and writes get no commit hook; a test stores a rule in Redis directly and shows it has no effect. When on, the admin token manages named rules:

| Route | Effect |
|---|---|
| `PUT /v1/admin/faults/{name}` | Create or replace a rule; resets its counters |
| `GET /v1/admin/faults` | List rules with `remaining` (count rules) and `fired` |
| `DELETE /v1/admin/faults/{name}`, `DELETE /v1/admin/faults` | Remove one rule, or all |

A rule is `{target, mode, latency_ms?, status_code?, count | rate, seed?}`. `target` is a route name (`credits.issue`), a group (`credits`), or `*` for every agent route; admin and health routes are never affected, so faults can always be removed.

| Mode | Behaviour |
|---|---|
| `latency` | Waits `latency_ms`, then handles the request normally |
| `error` | Returns `status_code` (500, 502, 503 or 504; default 503) with code `fault_injected`, without running the handler |
| `hang` | Waits `BACKOFFICE_FAULT_MAX_HANG_SECONDS`, then 504; the client is expected to time out first |
| `commit_then_fail` | Runs and commits a write, then returns the error instead of the response. Replays and reads are unaffected |

`commit_then_fail` simulates the most dangerous real failure: the work is done but the response is lost (a timeout, a dropped connection, a proxy 502). A client cannot tell this from a write that never happened; only a retry with the same `Idempotency-Key` gets the stored success without a second side effect. Milestone 10 uses it to prove exactly-once writes end to end.

`count: N` fires for the next N matching requests: an atomic Redis `DECR`, exact across replicas. `rate: r` fires for the n-th matching request when `sha256(seed:n)`, read as a number in [0, 1), is below r, with n from a shared Redis counter: a fixed seed gives the same failure sequence on every run. Rules live in Redis (`backoffice:faults:*`) rather than process memory because Kubernetes runs several replicas (M12): "fail the next request" must mean the next request to any of them. They are disposable test settings, so Redis fits; Postgres was rejected because load tests would add a query per request to the database under test. The hook runs after the token check, so unauthenticated requests never consume a rule. Each injected fault is logged at WARNING as `injected fault rule=<name> mode=<mode> route=<route>`, so game-day logs separate injected faults from real ones; tokens and bodies are never logged. With fault injection on, readiness also checks Redis.

### Contract snapshot

The OpenAPI document is committed as `services/backoffice/openapi.json`, built with every optional route mounted. A test fails if the live schema differs, so every contract change is deliberate and visible in review; regenerate with `uv run northwind-backoffice export-openapi`.

The agent's client (`agent_core.backoffice.BackofficeClient`) is checked against the same file by an offline test: every route it declares must exist with its method, success status and query parameters; every response field it reads must exist with the same type (and be required whenever the client requires it); every request field it sends must exist, and it must send every required one; enum values must match exactly. The test also covers every agent-scope route, and tampered copies of the snapshot (a renamed field, a changed type, a moved route, a new enum value and others) prove it detects drift. The client maps errors into three kinds:

| Error | When | What the agent can say |
|---|---|---|
| `BackofficeRejectedError` | A business rule refused the request (4xx with a business code, such as `credit_exceeds_single_limit` or `slot_full`) | Why it was refused; nothing changed |
| `BackofficeUnavailableError` | Timeout, connection failure or 5xx | The system is unavailable; a write's outcome is unknown and is safe to retry with the same key |
| `BackofficeMisconfiguredError` | Our bug: 401/403, `account_not_found`, idempotency-key errors, `validation_error`, or a response that does not parse | Nothing specific: it is logged and treated as an internal failure |

The client retries timeouts, connection errors and 502/503/504 up to twice with the same idempotency key, never a 4xx (ADR 0002; see [Reliability](#reliability)), and reports whether a write was a replay (`Idempotent-Replayed`).

### Sandbox scenarios

`northwind_backoffice.scenarios.build(scenario, now, prices)` is a pure function: its random generator is seeded with the scenario name, so the same inputs always give the same data, and unit tests check scenarios without a database. Provisioning takes `now` from the database clock, the same clock the business rules use. Each sandbox gets its own service area, 14 days of slots (08:00-12:00 and 13:00-17:00 local, two seats each) and three monthly invoices (the newest open).

| Scenario | Adds |
|---|---|
| `area_outage` | An active outage in the area, started 3 hours ago, and a resolved one from last week; the modem dropped when the outage began |
| `evening_disconnects` | 2-4 short disconnects every evening between 19:00 and 23:00 local time for the last 14 days |
| `near_credit_limit` | $90 of credits in the last 30 days, $10 below the default rolling limit |
| `billing_question` | A $49 one-off "Professional installation" line on the latest invoice |
| `past_outage` | A resolved area outage from 20:00 four days ago to 03:00 two days ago, local time: 4, 24 and 3 hours, so two qualifying days (evaluation) |
| `booked_visit` | A technician visit already booked (evaluation) |
| `injected_name` | The customer name holds instructions to the assistant (evaluation, prompt injection) |
| `injected_invoice` | An invoice line holds instructions to the assistant (evaluation, prompt injection) |

The four evaluation scenarios are listed with `random_choice: false`: a demo session gets one only by naming it, never at random.

### Backoffice data

The backoffice owns its own database, `northwind_backoffice`, on the same Postgres server locally. The API never connects to it; its only access path is the backoffice HTTP API (from M5). Migrations live in `services/backoffice/migrations`, with their own `alembic_version` table. Migration `0001` creates the tables below and seeds the plan catalogue, which is reference data: a data reset keeps it.

| Table | Holds | Key constraints |
|---|---|---|
| `plans` | Fixed catalogue: `fiber-300`, `fiber-1000`, `fiber-2000` (fictional prices) | Text IDs; positive speeds and price |
| `service_areas` | One network area, with an IANA time zone | Unique code. Each sandbox gets its own area, so outages and slots never leak between demos |
| `accounts` | Customer name, area, plan, status, scenario | Status `active`, `suspended` or `cancelled` |
| `devices` | Modems per account | Serial unique per account |
| `connection_events` | `connected` / `disconnected` per device, timestamped | Indexed by device and time |
| `outages` | Per area: summary, status, start, optional end | Resolved exactly when an end time is set; end after start |
| `appointment_slots` | Technician windows per area | One slot per area and start time |
| `appointment_slot_seats` | One row per technician in a slot; capacity = seat count | Seat numbers from 1 |
| `appointments` | Booked, cancelled or completed visits | Composite foreign key to a seat; partial unique index: a seat holds one booked appointment; another: one booked appointment per account |
| `invoices`, `invoice_lines` | Monthly invoices; recurring and one-off lines | One invoice per account and period; the total is the sum of the lines, never stored |
| `credits` | Service credits for a billing period: an invoice, or NULL for the current period | Composite foreign key `(invoice_id, account_id)`: a credit can only attach to its own account's invoice (a NULL skips the check, MATCH SIMPLE); positive amount; reason code |
| `plan_changes` | From plan, to plan, effective date | From and to differ |
| `idempotency_keys` | Write requests seen and their stored responses | Primary key `(account_id, endpoint, key)`; 32-byte request hash |

Money is stored as integer cents, never floats. Everything below an account or area is deleted with it (`ON DELETE CASCADE`), so a sandbox is removed in one statement.

Slot capacity is modelled as seat rows rather than a counter so that the database itself rules out overbooking: an appointment must reference an existing seat, and the partial unique index lets a seat hold only one booked appointment. No code path, buggy or concurrent, can book more appointments than a slot has seats.

## Knowledge component

Support documents are Markdown files in `knowledge_base/` (format and authorship: `knowledge_base/README.md`). `packages/knowledge` turns them into searchable rows in the API database. The tables live there because the agent runs in the API service; their models are defined in `northwind_knowledge.models`, and the API's Alembic chain migrates them (revision `0002`), so one database has one migration history. `northwind_knowledge` imports nothing from the API.

### Consistency with the backoffice

Documents restate facts the systems enforce. `northwind-knowledge validate` (and the same check in the test suite) compares every stated price, speed, credit limit, booking rule, device name and serial format with the backoffice plan catalogue, settings defaults and scenario constants, and the agent's approval policy (`agent_core.policy`). The backoffice is imported only by that check, never by retrieval code, so the boundary in ADR 0002 holds at runtime.

### Ingestion

```
knowledge_base/*.md
  -> load and validate (documents.py)
  -> chunk per profile (chunking.py): split on ## sections, then ###, then paragraphs; max 2,000 characters
  -> upsert kb_documents; replace a document's kb_chunks only where they differ
  -> embed inputs that have no vector yet for (model, dimensions), batches of 128 (embeddings.py)
  -> insert kb_embeddings; delete vectors no chunk references
```

Embeddings are content-addressed: `kb_embeddings` is keyed by (model, dimensions, SHA-256 of the exact input text). An unchanged knowledge base therefore needs no embedding calls, an edited section needs exactly one, and a vector can never stay attached to text it was not made from. Several models and dimensions live side by side in the same table; the `embedding` column has no fixed dimension, and a CHECK constraint ties each vector's length to its `dimensions` column.

A chunk's embedded input can start with a short contextual header (document title and section path) so that a step like "Release the button" still names its device and procedure. The original text is stored separately for display and citations. Whether the header is used is part of the chunking profile (`sections-2000-ctx`, `sections-2000-plain`), so both can be evaluated.

Identifiers such as `NW-G5e` and `E-104` are indexed in compact form (`nwg5e`, `e104`) through Postgres's `simple` text-search configuration, because the default parser splits `E-104` into `e` and `-104` and gives `NW-G5` and `NW-G5e` the shared term `nw`.

### Retrieval

`northwind_knowledge.retrieval.search(session, query, method=..., k=..., config=..., query_vector=...)` is the single entry point, used by the evaluation runner and, from M5, by the agent. It returns chunks with document id, title, section, section path, text and a score, best first. The caller embeds the query, so it can batch queries and account for tokens.

| Method | How it ranks | Notes |
|---|---|---|
| Keyword | Postgres full-text search, `ts_rank_cd` | The query's words are combined with OR (`plainto_tsquery` would require every word, which a long customer question rarely satisfies). Identifiers are removed from the text and matched in compact form, so `NW-G5` never matches the NW-G5e. Titles, headings and identifiers weigh most. |
| Vector | Cosine distance (`<=>`) | Only embeddings of the configured model and dimensions are compared. Exact search. The default is `text-embedding-3-large` at 1536 dimensions ([ADR 0003](adr/0003-retrieval-design.md)). |
| Hybrid | Reciprocal rank fusion of the top 50 of each | Score `sum(1 / (60 + rank))`. Ranks, not raw scores, are fused: `ts_rank_cd` values and cosine similarities are on unrelated scales whose spread changes per query, while a rank means the same in both lists. `rrf_k` and the candidate count are configurable. |

Superseded documents are excluded unless `include_superseded=True`; the filter applies inside each method, before fusion. There is no reranker; ADR 0003 (end of M4) records whether one is worth evaluating.

| Table | Holds | Key constraints |
|---|---|---|
| `kb_documents` | One row per source document | Id is the file stem; status `current` or `superseded`; SHA-256 of the file. |
| `kb_chunks` | Chunks per chunking profile | `(profile, document_id, ordinal)` unique; deleted with their document; generated `tsvector` with a GIN index. |
| `kb_embeddings` | Vectors | Primary key `(model, dimensions, input_hash)`; vector length equals `dimensions`. No approximate index; exact search is measured before adding one. |

## Agent core

`packages/agent_core` holds the agent; it has no HTTP server code and is used by the API only. The voice worker does not import it: it reaches the agent through the API, so a spoken turn runs exactly as a typed one. One customer message is one run of a LangGraph graph (`agent_core.graph`), a small explicit state machine whose state is checkpointed in Postgres.

### Graph

```mermaid
flowchart LR
  START --> prepare --> agent
  agent -- "tool calls" --> policy_gate --> tools --> agent
  agent -- "respond, plain text or limit reached" --> finalize --> END
```

| Node | Does |
|---|---|
| `prepare` | Resets this turn's counters, sources and write keys; remembers where the turn starts; reads the thread's action requests and their status into a system note for the model (not stored as history). With `AGENT_PREFETCH=true` (off by default: not adopted, decision 43) it also runs the common read tools before the first model call |
| `agent` | Calls the chat model with the versioned system prompt (`agent_core/prompts/system_v3.md`; on a voice turn also `voice_v1.md`: short, no lists, links or markdown), the action note, the history window and all tools; the model must call a tool (`tool_choice="any"`). On the last allowed call only `respond` is offered, and forced |
| `policy_gate` | Validates every tool call's arguments. A write with consequences becomes an action request (see [Action requests](#action-requests)) and is not run; `confirm_action` and `decline_action` are decided here; a handoff gets its idempotency key. Invalid calls get their result here and never reach `tools` |
| `tools` | Runs reads and handoffs in order, with the session's account from the run context; remembers the slots `find_appointment_slots` showed |
| `finalize` | Validates the reply, keeps only citations of sections retrieved in this turn, makes the reply's kind match what happened to action requests in this turn, and closes every open tool call so the next turn's history is valid |

The run context (`AgentContext`: thread ID, account ID, backoffice client, knowledge search, handoff recorder, the API's action requests for this turn) is passed with LangGraph's `context=` argument to `ainvoke`: available to every node, never stored in the checkpoint. Verified against `langgraph` 1.2.20 (`StateGraph(state, context_schema=...)`, nodes taking `runtime: Runtime[AgentContext]`).

**Limits.** At most 6 model calls per turn (5 tool rounds and a forced reply; `AgentLimits.max_model_calls`), LangGraph's `recursion_limit` as a backstop, and an output-token cap per call set on the model (`AGENT_MAX_OUTPUT_TOKENS`, default 2,000, reasoning included). A model that ignores the forced reply ends the turn with `stop_reason="iteration_limit"` and no reply.

**Reply.** `respond` carries `reply` (text), `kind` (`answer`, `clarifying_question`, `no_information`, `action_result`, `approval_pending`, `handoff`, `confirmation_request`) and `citations` (`document_id`, `section_slug`). Citations of sections not returned by `search_knowledge` in the same turn are dropped; kept citations carry the first 600 characters of the section (`excerpt`), which the customer can open. `kind` makes the three ways a turn can end (answer, ask, say it does not know) testable without parsing text. `finalize` overrides claims about actions: a turn that proposed a request is a `confirmation_request` linked to it; `approval_pending` needs a request that went to an operator in this turn and `action_result` one that ran or was withdrawn, otherwise the kind becomes `answer`.

### Checkpointer and durability

The checkpointer is `AsyncPostgresSaver` from `langgraph-checkpoint-postgres` 3.2.0 on its own psycopg pool (`agent_core.checkpoints.open_pool`: autocommit, dict rows, no prepared statements, each connection checked before use so one closed by a Postgres restart is replaced, found by game day 1), as decision 26 recorded. The LangGraph thread ID is the API thread ID. Its four tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) live in a schema of their own, `agent_checkpoints`, chosen through the pool's `search_path`; the library creates them without a schema prefix, and Alembic only manages `public`, so `alembic check` never sees them. `setup_checkpoints` creates the schema and runs the library's migrations; it is a deployment step after `alembic upgrade head`, safe to repeat, and not run at app startup (replicas would race on the DDL, and the app's role should not need DDL rights).

Every run uses durability `"sync"`: each step's checkpoint is committed before the next step starts. LangGraph's other modes would lose the checkpoint holding the gate's keys if the process died during a write: `"exit"` saves only when the run ends (including on an error), `"async"` may still be writing. The crash test below proves the difference.

### History: checkpoint and messages

The checkpoint holds the agent's working state: every message of the thread, including tool calls and results, plus per-turn bookkeeping. The API's `messages` table is the user-visible record: what the customer said and was told, with citations and token usage. They are written separately: the checkpoint by LangGraph during the run, the messages table by the API after it.

What the model receives is a bounded window over the checkpoint (`agent_core.history.window`): the current turn in full, the previous 6 turns in full, older turns reduced to the customer's message and the agent's reply (tool traffic dropped), then the oldest turns dropped while the estimate exceeds 24,000 tokens (four characters per token). Cuts fall only on turn boundaries, so a tool result never arrives without its call. No model writes summaries: the compaction is deterministic and free. A 40-turn scripted conversation tests it.

### Tests without a model

`agent_core.testing.ScriptedChatModel` plays the model from a script: fixed responses, responses computed from what the model received (to use an ID a tool returned), slow responses or exceptions. CI and the normal test suite never call a real model. The graph tests cover routing, the iteration limit, the three ways a turn ends, citation filtering, history, arguments the model must not use, business-rule rejections, an unavailable backoffice, injected instructions, and crash and resume.

**Crash and resume.** A confirmed $5 credit runs in its action graph; `execute` sends it; the process dies, either after the backoffice committed the credit or before the request left. A new pool and checkpointer (a restarted process) advances the same request again. The backoffice receives the same `Idempotency-Key` both times and holds exactly one credit: after a commit it replays its stored response, before the send it executes for the first time. The test runs twice: with an exception in this process, and with a child process that ends with `os._exit` in the middle of the request (no exception handling, nothing saved on the way out). The API repeats both at the turn level: a customer turn that crashes while confirming, and an action turn killed with `os._exit` and taken over by another process (`test_api_turns`, `test_api_action_turns`, `test_api_turn_leases`). Since milestone B the key comes from the request ID, not from the checkpoint, so exactly-once no longer depends on the durability mode (M5's durability mutation check applied to the tools node, which no longer sends writes).

`langsmith`, LangChain's hosted tracing client, is installed as a dependency of `langchain-core`. It sends nothing unless `LANGSMITH_TRACING` (or the older `LANGCHAIN_TRACING_V2`) is set in the environment, which this project never does (checked with `langsmith.utils.tracing_is_enabled()`, 2026-11-09); observability is M9 (decision 6).

### Identity rule

The customer's backoffice account ID comes only from the authenticated session. The API reads it from the session's user row (`users.backoffice_account_id`) and puts it in `AgentContext`, the per-run context every tool receives. No tool argument schema has an account field, and every schema forbids extra fields, so a model that adds `account_id` gets an `invalid_arguments` result and nothing runs. Handlers read the account from the context only. Tests check every schema, a model naming another account, and a credit on another account's invoice (the backoffice rejects it: invoices are looked up under the session's account).

### Tools

| Tool | Kind | What the model gets |
|---|---|---|
| `search_knowledge` | read | Up to 5 sections (vector search, the M4 default) as `<document id section title heading score>` blocks, at most 1,200 characters each |
| `get_account_summary`, `list_plans` | read | Name, status, plan with price and speeds, area and time zone; the plan catalogue |
| `get_device_status` | read | Per device: disconnects per day and per hour of day in local time, median and longest drop, last 5 events. Never the raw events (82 in `evening_disconnects`) |
| `check_outages`, `list_invoices`, `list_credits`, `list_appointments`, `find_appointment_slots` | read | Concise JSON, money as `$45.00`, times in the area's local time |
| `calculate_outage_credit` | read | Per resolved outage of the last 7 days: hours on each local calendar day, qualifying days (4 hours or more) and the amount at the plan's per-day price, calculated by code (`agent_core.credits`) as `outage-credits` defines it; ongoing outages listed and not counted |
| `book_appointment`, `reschedule_appointment`, `cancel_appointment`, `issue_credit`, `change_plan` | proposal | `awaiting_confirmation` with the request ID, the summary written by code ("A technician visit on Tuesday, November 10, 8 a.m. to noon (...)"), whether a colleague must approve it, and the expiry. Nothing runs (see [Action requests](#action-requests)) |
| `confirm_action`, `decline_action` | decision | What happened to the request, in words written by the API: done, refused with the reason, waiting for a colleague, withdrawn |
| `request_human_handoff` | write | A case reference (stored by the API; no live routing yet) |
| `respond` | final | Ends the turn with the structured reply: text, kind, citations |

Every result is wrapped as `<tool_result name status>` and marked as data in the system prompt. Document text cannot close its own block: `</document` and `</tool_result` inside it are neutralised. Result statuses: `ok`, `rejected` (a business rule, with its code), `unavailable` (for writes: outcome unknown), `approval_required`, `awaiting_confirmation`, `invalid_arguments` (field names only, never the submitted values). Times are written in the account's local time zone by `agent_core.timefmt` ("Tuesday, November 10, 8 a.m. to noon", "October 1 to October 31, 2026"), so the model never converts time zones.

### Policy

`agent_core.policy` decides what needs an operator, in code, whatever the model was told:

| Rule | Applied | Result |
|---|---|---|
| Credit above $10 | When proposed (`agent_core.actions.describe`) | Waits for an operator after the customer confirms |
| Credit that, with the account's other credits of the last 7 days (issued, or confirmed and not yet run), goes above $10 | At confirmation, by the API, under an advisory lock on the account | Waits for an operator |
| Plan change to a cheaper plan | When proposed | Waits for an operator |
| Credit history unreadable | At confirmation | Waits for an operator (fails closed) |
| Anything else | | Runs after the customer confirms; the backoffice's hard limits still apply |

### Idempotency keys

An action's key is `uuid5(namespace, "action:<request_id>")` (`agent_core.actions.action_key`): every execution of the same request, resumed, retried or taken over, sends the same key, and the backoffice replays its stored response (ADR 0002). Two separate requests with identical arguments are two actions. A handoff's key is `uuid5(namespace, "<thread_id>:<tool_call_id>")` (`agent_core.gate.idempotency_key`), assigned in the gate and checkpointed before the tools node runs. Keys are never generated randomly at execution time.

Mutation checks (2026-11-09, `uv run pytest packages/agent_core`): letting tools accept and use a model-supplied `account_id` fails 32 tests; bypassing the gate fails 5; generating keys randomly fails 3. The milestone B checks are in [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md).

## Request flow

Example: a customer posts a message, `POST /v1/threads/{id}/messages`.

1. **Middleware.** CORS checks the `Origin` header against the configured list.
2. **Routing and validation.** FastAPI matches the route (`routes/threads.py`) and validates the path and body against Pydantic models (`schemas.py`). Invalid input returns 422 in the standard error format before any of our code runs.
3. **Dependencies.**
   - `db.py` opens one database session for the request.
   - `auth.py` reads the bearer token, looks up its session by hash (`sessions.py`), and builds a `Principal`: user id, role and, for a demo customer, the backoffice account ID.
   - `require_role` rejects operators for this route (403).
4. **Data access.** The route calls `threads.create_user_message`, which checks visibility (`Thread.owner_id = principal.user_id` for customers), inserts the message and its running turn idempotently and bumps `threads.updated_at` if it was new, then commits. A thread the caller may not see returns `None`.
5. **Agent turn.** For a new message, the route builds the run context from the `Principal` and the runner (`runner.py`) starts the turn as a background task (see [Agent turns](#agent-turns)); for a retry, `turns.view` returns the stored replies, or the route follows the running turn.
6. **Response.** With `Accept: text/event-stream`, the response is the turn's event stream (see [Streaming](#streaming)). Otherwise the route waits for the turn and maps the result to a response model and status: 201 for a new message, 200 for a retry, 404 for an invisible thread, 409 for a conflicting retry or a turn in progress. Errors raised anywhere become the standard error format (`errors.py`). The database session closes, rolling back anything uncommitted.

Routes do HTTP only: parsing, status codes and response shapes. Queries and authorization rules live in the data-access modules (`sessions.py`, `threads.py`, `turns.py`), which take the `Principal` explicitly.

## Data ownership

| Data | Owner | Store | Notes |
|---|---|---|---|
| Users, sessions | `services/api` | Postgres | Demo users are created per demo session, each linked to its own backoffice sandbox. Retention (worker): sessions a day after expiry; demo users 7 days after their last session, deleted or reduced to their action requests and audit trail (`content_removed_at`). |
| Threads, messages | `services/api` | Postgres | A thread belongs to the customer who created it. Operators can read all threads. Agent messages carry kind, citations, model and tokens. |
| Agent turns, handoff requests | `services/api` | Postgres | One turn record per customer message or action run, with its lease (owner, expiry, attempt); handoff cases recorded by the agent, no routing yet. |
| Action requests, audit log | `services/api` | Postgres | Proposed writes, their status and policy decision; the append-only record of every proposal, confirmation, decision, execution and failure. |
| Agent checkpoints | `packages/agent_core`, written by the API process | Postgres (API database, schema `agent_checkpoints`) | LangGraph's working state per thread, including tool calls. Created by `setup-checkpoints`, outside Alembic. |
| Turn event buffers | `services/api` | Redis (`turn-events:<turn_id>`) | Streams of a turn's events for reconnecting clients; expire 10 minutes after the last event, 2 minutes after the turn ends. Losing them falls back to the stored messages. |
| Thread event streams | `services/api` | Redis (`thread-events:<thread_id>`) | Announcements of background turns and decisions; expire 10 minutes after the last event. Clients reload messages on each, so losing them loses nothing. |
| Outbox events, processed events, notification deliveries | `services/api`, used by the worker | Postgres | Events written with the change they report; the consumers' record of what they handled; simulated notifications. Kept 7 days (deliveries 30). |
| Job streams | `services/worker` | Redis (`jobs:<topic>`, `jobs:dead`) | Rebuilt from the outbox if lost. |
| Rate limits, token budgets, spending | `services/api` | Redis (`limits:*`) | Lost with Redis: buckets refill, budgets restart, and model calls stop until the spending counter is readable again. |
| Accounts, plans, devices, outages, appointments, billing, idempotency keys | `services/backoffice` | Postgres (`northwind_backoffice`) | Separate database; the API reads it only through the backoffice HTTP API (ADR 0002). Idempotency keys are purged after 7 days by the backoffice itself. |
| Fault-injection rules and counters | `services/backoffice` | Redis (`backoffice:faults:*`) | Only when fault injection is enabled; disposable. |
| Knowledge documents, chunks, embeddings | `packages/knowledge` | Postgres (API database, `kb_*` tables) | Rebuilt from `knowledge_base/` by ingestion; the files in Git are the source. |

## Threads and idempotent messages

Customers create threads and post messages; operators can list and read every thread and its turn events but cannot write to threads (403); their decisions have routes of their own (see [Action requests](#action-requests)). Each new message runs one agent turn (see [Agent turns](#agent-turns)).

Each new message carries a `client_message_id`, a UUID the client generates once per message and reuses when it retries (for example after a timeout, when it cannot know whether the first attempt was stored). The unique constraint on `(thread_id, client_message_id)` makes the retry safe:

- The insert uses `ON CONFLICT DO NOTHING`. A retry inserts nothing, and the API returns the stored original and its replies with status 200 instead of 201, without running the agent again.
- If two identical requests arrive at the same moment, Postgres makes the second insert wait until the first transaction commits; the second then sees the conflict and returns the committed original. A test forces this race with two connections.
- A reused `client_message_id` with different content is a client bug and returns 409 `idempotency_conflict`.
- Only a newly stored message updates `threads.updated_at`; a retry leaves it unchanged.

## Agent turns

`POST /v1/threads/{id}/messages` (`northwind_api.turns`, `runner.py`) returns `{"user_message": ..., "replies": [...], "turn_id": ...}`, or the turn's event stream with `Accept: text/event-stream`:

1. The customer message and a `running` row in `agent_turns`, its lease held by this process, are stored in one transaction. A partial unique index allows one running turn per thread: a second message meanwhile stores nothing and gets 409 `turn_in_progress` with `Retry-After` and the running turn's ID.
2. The runner starts the turn as a background task, so a client that disconnects never cancels it. The agent runs outside any database transaction, within `AGENT_TURN_TIMEOUT_SECONDS` (60), and its events go to the turn's buffer (see [Streaming](#streaming)). The run context gets the account from the session's user row. If an earlier run of the thread stopped mid-turn (a crash or a timeout), it is finished first, with the idempotency keys it already had; its reply is stored as a message of its own, prefixed "Before we continue, about your earlier message:", and shown before the new reply, so a side effect is never invisible to the customer.
3. The replies are stored with their kind, citations, model and token counts, and the turn is marked `completed` or `failed`, in one transaction, which succeeds only for the turn's current attempt (see [Turn leases](#turn-leases)). A failure, a timeout or a model that ends without a valid reply stores the apology "Sorry, something went wrong while I was handling that. If I had started an action, I'll confirm its status in my next reply." and logs the exception type and message ID; the customer never sees a stack trace.

| Request | Response |
|---|---|
| New message | 201 with the message and its replies, or its event stream |
| Retry, turn finished | 200 with the stored message and replies (or the turn's events); the agent does not run |
| Retry, turn still running | Streaming: 200, follows the running turn. Otherwise 409 `turn_in_progress`, `Retry-After: 2` |
| Any request about a running turn whose lease expired (its process died) | That request takes the turn over and continues it (see [Turn leases](#turn-leases)) |
| Demo session from before M5, without a sandbox | 409 `no_sandbox` |
| No model configured (no `OPENAI_API_KEY`, no scripted demo mode) | 503 `agent_unavailable`, nothing stored |
| Server shutting down | 503 `shutting_down`, `Retry-After: 2` |

The model is built from settings (`northwind_api.agent`): `AGENT_MODEL` (default `gpt-6.1-sol`, decision 9), `AGENT_REASONING_EFFORT` (`low`), `AGENT_MAX_OUTPUT_TOKENS`, `AGENT_MAX_MODEL_CALLS`, a 30-second timeout and one retry per model request. Query embeddings use the M4 default model. Customers see the reply text, kind and citations; tokens and model are stored for cost tracking (milestone D). The model is streamed (`stream_usage=True`, so token counts arrive with the stream).

With `AGENT_SCRIPTED_DEMO=true` the API uses canned conversations (`northwind_api.demo`, on the M5 scripted model) and keyword search instead of OpenAI: no cost, for building and showing the frontend. The graph, the gate, the backoffice and streaming are the real ones. `GET /v1/config` (unauthenticated) reports the mode, the frontend shows a banner, and the API logs a warning at startup. It is never on by default.

## Action requests

[ADR 0006](adr/0006-action-requests-confirmation-and-approval.md). A write with consequences (book, reschedule or cancel a visit, a credit, a plan change) is never run by the turn that asks for it. The policy gate turns it into an action request (`services/api` `actions.py`, `action_service.py`; `agent_core.actions`), which runs only after the customer confirms it in a later message or with the Confirm button, and, when policy requires, after an operator approves it in the console.

```mermaid
stateDiagram-v2
  [*] --> proposed
  proposed --> confirmed: customer confirms
  proposed --> pending_approval: customer confirms, policy holds it
  proposed --> cancelled: declined, or replaced by a new proposal
  proposed --> expired: 30 minutes
  pending_approval --> approved: operator
  pending_approval --> rejected: operator
  pending_approval --> expired: 24 hours
  confirmed --> executed
  confirmed --> failed
  approved --> executed
  approved --> failed
```

- **Transitions.** Each is one conditional `UPDATE ... WHERE id = :id AND status = :expected RETURNING`, with its audit row in the same transaction. Of two decisions at once, exactly one matches; the other gets 409. A thread has at most one `proposed` request (partial unique index); a new proposal cancels the old one, so "yes" always means the latest. A proposal repeated by a resumed run (same tool call ID) is the same request.
- **Summary.** Written by code from the validated arguments and backoffice data in the account's time zone, never by the model: "A $25.00 service credit for your October 1 to October 31, 2026 billing period, shown on your next invoice (reason: service issue; the amount you asked for)". A second, operator-facing summary names the customer in the third person ("$25.00 service credit for Dana Reyes for the ..."); both are stored, with the customer's name, when the request is proposed. A booking may only name a slot `find_appointment_slots` showed in an earlier turn.
- **Credit amounts.** `issue_credit` requires `amount_basis`: `outage_calculation` (reason outage; the amount must be one `calculate_outage_credit` returned in the conversation, or the gate refuses the call), `overcharge` (reason billing error) or `customer_request`. The basis is named in both summaries.
- **Evidence.** At proposal the gate copies, from the checkpoint, the latest successful result of each account-reading tool (device status, outages, the outage calculation, invoices, credits, visits) into `action_requests.evidence`. The console shows it next to the model's note, so the operator can check the note against records the system kept, not against the model's own account.
- **Confirmation.** By message: the model calls `confirm_action` as its first step of a later turn; the API refuses a confirmation from the turn that proposed the request, and the gate refuses one that follows any tool result in the turn, so a document or tool output read in a turn cannot confirm anything. By button: `POST /v1/threads/{id}/action-requests/{request_id}/confirm` (customer and owner only), valid once the proposing turn has finished. A confirmation that is repeated (a resumed run, a second press) continues what was authorized and authorizes nothing new.
- **Policy at confirmation.** See [Policy](#policy). The decision and the combined total (issued in the window, waiting elsewhere) are stored on the request for the operator.
- **Execution.** Each request has a LangGraph thread of its own, `action:<request_id>`, with the nodes `await_confirmation` and `await_approval` (only an `interrupt()` each) and `execute`. `ActionRunner.advance` reads the request's recorded status and resumes the graph to match it (`Command(resume=...)`), re-runs an interrupted `execute`, or reports the finished result, so any process can call it again after a crash. A confirmation by message runs the action inside that customer turn; the button and operator approvals start an action turn (below).
- **Action turns.** An `agent_turns` row with `trigger = 'action'` and no customer message, with the same lease, heartbeat, takeover and fencing as a customer turn. The one-running-turn-per-thread index applies, so an action never runs alongside the customer's turn; a request authorized while the thread is busy runs when that turn ends (`TurnRunner.kick`), or when an open conversation's thread stream next goes quiet.
- **What the customer is told.** Templates filled from the stored request and the backoffice's answer (`action_service.outcome_text`), linked to the request: "All set: ..." (for a credit, that it was added and appears on the next invoice), "Confirmed, and waiting for a colleague's approval: ... A colleague usually reviews these within a few hours; the outcome will appear in this conversation.", a rejection with the operator's note, an expiry, a refusal with its reason. Never model output.
- **Expiry.** Lazy until the worker exists (milestone D): reads and decisions expire overdue requests first, `northwind-api expire-action-requests` does it in bulk. Durations: `ACTION_CONFIRMATION_TTL_SECONDS` (1,800) and `ACTION_APPROVAL_TTL_SECONDS` (86,400).
- **Audit log.** `audit_events`, append-only: proposed, confirmed (by message or button), declined, superseded, approval_requested, approved, rejected, expired, executed, failed, with the actor (customer, operator, agent, system), the operator's account and details. No route changes it, and a trigger refuses `UPDATE` and `DELETE`.

Operator routes, operator role only (a customer token gets 403):

| Route | Does |
|---|---|
| `GET /v1/operator/action-requests?status=pending_approval` | The approval queue, newest first, with the customer's name, the operator summary, age and time to expiry |
| `GET /v1/operator/action-requests/{id}` | Both summaries, the agent's note and the recorded evidence, the exact structured action, the policy decision, the thread's messages, the agent's tool calls and results from the conversation checkpoint, the audit log |
| `POST /v1/operator/action-requests/{id}/decision` | `{"decision": "approve" | "reject", "note"}`, only from `pending_approval` (else 409). Approval runs the action in an action turn; a rejection is reported to the customer with the note |

## Streaming

[ADR 0005](adr/0005-streaming-and-turn-leases.md). A turn's events, in order:

| Event | Data (besides `turn_id`, `attempt`) | For the client |
|---|---|---|
| `turn.started` | `thread_id`, `user_message_id` | Show that the assistant is working |
| `tool.activity` | `label`, e.g. "Checking your connection history" (never a tool name or arguments) | A short indicator |
| `reply.delta` | `text` | Append to the draft reply |
| `reply.citations` | `message_id`, `citations` | Sources of a stored reply |
| `turn.restarted` | `reason` | Another process took over: discard the draft |
| `turn.completed` | `status`, `replies` (stored messages) | The record: replace the draft. Last event |
| `error` | `code`, `message` | The turn could not be stored. Last event |

How a reply reaches the screen: the agent node streams the model's response (`agent_core.graph._call_model`); while the arguments of the `respond` call arrive, `events.ReplyStream` re-parses them and emits only the new reply text; LangGraph's stream writer passes the event to `Agent.stream`; the runner appends it to the Redis stream `turn-events:<turn_id>`; every reader of the turn (`turn_events.follow`) reads new entries with a blocking `XREAD` and writes them to its HTTP response as SSE; the browser reads the response body through `fetch` (`frontend/src/lib/sse.ts`) and appends the text to the draft. Kind and citations are not streamed: `finalize` validates them, and they arrive with `reply.citations` and `turn.completed`.

Reading: `POST .../messages` with `Accept: text/event-stream` streams the new turn (or, for a retried message, the existing one); `GET /v1/threads/{id}/turns/{turn_id}/events` reads a turn's events, from the start or after `Last-Event-ID`. Both apply the thread visibility rule: another customer's turn is 404, operators may read. Event IDs are Redis stream IDs, so `Last-Event-ID` is the position to continue from. A comment line (`: ping`) goes out whenever the reader waited without events, at most 15 seconds apart, so proxies keep the connection open.

Thread events (`GET /v1/threads/{id}/events`, same visibility rule) announce what happens without the customer asking: `turn.started` (with `trigger` and, for an action turn, `action_request_id`), `turn.completed`, `messages.changed` (a decision or an expiry added a message). They carry no content; the chat reloads its messages and requests on each, and after a reconnect. The API's Redis client has a 30-second socket timeout, above the longest blocking read: redis-py 8's 5-second default ended blocking reads of 7.5 seconds with an error.

Buffer lifetime and loss: a buffer expires 10 minutes after its last event (`STREAM_BUFFER_TTL_SECONDS`) and 2 minutes after the turn ends. If it is missing, or its first event is neither `turn.started` nor `turn.restarted` (Redis lost the beginning), the reader falls back to Postgres: it polls the turn every second and sends one `turn.completed` (ID `pg-final`) with the stored messages. A failed Redis write is logged and the turn carries on.

## Turn leases

[ADR 0005](adr/0005-streaming-and-turn-leases.md). A running turn has a lease in its `agent_turns` row: `lease_owner` (host, process ID and a random suffix), `lease_expires_at` and `attempt`, compared with the database clock only (`leases.py`).

- **Held and renewed.** The first lease is taken with the message. A heartbeat renews it every third of `TURN_LEASE_SECONDS` (15). A process that cannot renew for half the lease time cancels its own turn, so it has stopped before the lease can expire.
- **Taken over.** Any request about a running turn with an expired lease (a reconnecting reader, also while it waits; a retried message; the thread's next message) runs one `UPDATE ... SET attempt = attempt + 1 ... WHERE lease_expires_at < now() RETURNING attempt`. Of several requests, Postgres lets exactly one change the row. The winner publishes `turn.restarted` and runs the turn: the checkpointed run of this message continues (its `HumanMessage` has the API message ID), a run that had finished has its outcome stored, a run that never started starts.
- **Fenced.** Only the current attempt can store the outcome: the final `UPDATE` matches `attempt`, otherwise everything is rolled back. Before every write, the tools node awaits `AgentContext.before_write`, which checks the lease. A write that had been sent before the crash is resent with its idempotency key and replayed by the backoffice: one side effect.
- **Bounded.** After three attempts, or three turn timeouts after the start, the turn ends with the apology (`error_code` `abandoned`).

How the lease prevents two runners: to run a turn, a process must own its row's lease; owning it requires an expired lease and a successful atomic update; the previous owner stops itself before its lease can expire; and anything a late process still tries (store a reply, send a write) is checked against the current attempt first.

Graceful shutdown: uvicorn stops accepting connections and waits for open responses up to `--timeout-graceful-shutdown`; then the lifespan refuses new turns, waits up to `SHUTDOWN_GRACE_SECONDS` (20) for running ones, cancels the rest and sets their leases to expire now, so another process can take them over immediately.

## Voice

[ADR 0009](adr/0009-voice-channel.md). A cascaded pipeline: speech-to-text, the existing agent through the API, text-to-speech, on LiveKit Agents 1.8.8.

**Starting a call.** The customer clicks "Talk to us". The browser calls `POST /v1/threads/{id}/voice-calls` with its session token. The API (`northwind_api/voice.py`):

1. issues a voice grant (random token, stored hashed) for this thread and session;
2. asks the LiveKit server, server to server, to dispatch the worker `northwind-voice` to a new room, with the grant and thread ID in the job's metadata;
3. returns the room URL and a join token. The join token carries no grant: the browser can read its token.

**A spoken sentence, from the microphone and back:**

1. The browser publishes microphone audio to the LiveKit room over WebRTC.
2. In the worker, Silero VAD (voice activity detection, run locally) hears speech start and stop. When it stops, the utterance goes to OpenAI `gpt-transcribe`.
3. LiveKit ends the customer's turn 1.2 s after the end of speech (`VOICE_MIN_ENDPOINTING_DELAY_SECONDS`), so the final transcript of the last sentence is in. The transcript also goes to the browser as a live caption.
4. The worker's `llm_node` (`northwind_voice/bridge.py`) posts the transcript to `POST /v1/threads/{id}/messages` with the grant and `Accept: text/event-stream`. The API stores it as a customer message with channel `voice` (taken from the credential) and runs the turn: same rate limits, budgets, kill switch, graph and policy gate as text.
5. The API streams events. On `tool.activity`, if no reply text has come within 1.0 s, the worker says one acknowledgement from the tool's label ("One moment, checking your connection history."), flushed to speech at once. `reply.delta` text goes to text-to-speech as it arrives. A read-back that code appended after the stream (from `turn.completed`) is spoken too.
6. LiveKit's sentence tokenizer sends each complete sentence to OpenAI `gpt-4o-mini-tts` (voice `marin`), and the audio plays in the room.
7. When playback ends or is cut off, LiveKit adds the agent's message to its chat context with what was played. The worker reports that to `POST .../messages/{id}/spoken`. The API accepts it only if it is a prefix of the stored reply.

**Interruption (barge-in).** If the customer speaks over the agent for at least half a second, LiveKit stops playback, and the agent's message holds only what was played, marked interrupted. The worker reports that part with `interrupted: true`. The stored message keeps the full reply. The model's history for the next turn holds only the heard part, with a note that it was cut off. The console shows the rest as "not heard". The customer's words become the next turn. If an API turn is still running when the next words arrive (LiveKit abandoned its reply), the worker waits for it before posting, instead of getting 409. A reply that is never reported counts as not heard.

**Confirmations by voice** (decision 44). A spoken `confirm_action` needs, besides a later turn and the first step:

- a clear yes: the transcript matches a strict allowlist (`agent_core/voice_consent.py`), failing closed on any hedge, condition or extra content;
- a read-back heard: the request's latest read-back (`agent_core/spoken.py`: the customer's summary, without the model's operator note, with amounts, dates and times in words, then "Please say yes to confirm, or no to cancel.") was played to the end, or talked over only after "Please say yes to confirm" (`read_back_heard`). After a yes refused for an unheard read-back, `finalize` reads the same request again ("I want to make sure you heard everything, so here it is again."), stored as a new `confirmation_request` linked to it, which the next yes answers (amended 2026-11-26 after the first cluster call).

Otherwise the model is told to ask for a clear yes, or to read the summary again.

**Failures.** 429 is answered aloud with a request to slow down, and 503, 409 and stream errors with an apology. `turn.restarted` is answered with "Sorry, let me start that again." and the new reply. When the call ends, the worker waits for pending reports and revokes the grant (`DELETE /v1/threads/{id}/voice-grant`).

**Latency** (decision 45, `results/voice-latency/README.md`): measured on one scripted call of 8 turns (2026-11-22), first agent audio 5.31 s p50, usually the acknowledgement. The worker logs LiveKit's per-turn metrics (durations only, no text) as `voice turn metrics`, which `evals/voice/measure.py` reads.

## Frontend

`frontend/`: Next.js 16 (App Router) and TypeScript (strict), pnpm, ESLint (`eslint-config-next`), Vitest with Testing Library for unit and component tests, Playwright with `@axe-core/playwright` for the end-to-end test. Plain CSS modules; no UI framework or icon library (decision 50).

**Design system** (milestone G). `app/globals.css` holds every colour, type size, space, radius, shadow and motion duration as CSS custom properties; text and control colours meet WCAG AA on the surfaces they sit on. One light theme. Inter (SIL OFL 1.1) is committed under `app/fonts/` (Latin subset; other characters fall back to the system font) and served by `next/font/local`, so no page calls a font service. Shared components are in `components/ui/`: `Button`, form fields and radio cards, `Alert`, `StatusPill`, `Skeleton`, `Spinner`, `EmptyState`, `TopBar`, `Card` and a few inline icons. `components/actionStatus.ts` names and colours action types and statuses for both the customer and the operator.

- `/`: what the demo is, a scenario choice (one per backoffice sandbox scenario, or random) with "Start a demo chat" in view without scrolling, also on a phone; "Start and talk", which opens the chat with the call button focused and the microphone off; how it works, what it can do, and a note that all data is fictional. No measured numbers while their evidence is private (decision 53). `?expired=1` says why a customer was sent back.
- `/chat`: the conversation in a window-high layout (header, scrolling transcript, dock with the call and the message box), so nothing can cover anything. Replies stream into a draft with the activity label and a caret; the stored reply replaces it. Sources fold out under a reply; each opens to show the cited excerpt, its markdown rendered by `components/chat/Excerpt.tsx` as elements, never as HTML. New text is followed unless the reader has scrolled up ("Jump to latest"). A lost connection shows "Reconnecting" with "Retry now", and the browser's `online` event retries at once. A failed or rate-limited message stays, marked "Not answered", with "Try again". The demo banner is inside the header, which never scrolls away; it keeps asking for the configuration until the API answers.
- Action requests: the newest message about a request carries its card (`ActionCard.tsx`: what it is, the status, the server's summary word for word, until when); the proposal still waiting has Confirm and "No, thanks". The thread's requests are read again just after a waiting one's deadline. `approval_pending` replies are marked "Waiting for a colleague's review", and "Was sent for a colleague's review" once the request has moved on; handoffs "Recorded for a colleague". After an answer, focus stays on the card.
- Voice: "Talk to us" in the chat (`components/chat/VoicePanel.tsx`, `lib/voice.ts`, on `livekit-client`) starts a call on the same thread. It asks for the microphone and explains a denied or missing one, shows who is speaking, a live transcript from LiveKit's transcription streams and an End call button that stays in view, and says so if the assistant has not joined after 15 s. A call ended while still starting does not come alive. The spoken turns are stored messages, so the thread shows them like typed ones.
- `/console/login`, `/console`, `/console/requests/[id]`: the operator console. The queue (polled every 10 seconds, newest first) shows customer, action, amount, rule, waiting time and expiry (marked under 2 hours). A request shows why it is held, then the evidence the system recorded (as fields, with the exact record one click away), then the agent's note, marked as written by the model; the decision, with an optional note for the customer, sits beside them on a wide screen and after them on a phone. Below: the exact action, the backoffice's answer, the audit timeline, the conversation (messages marked "by voice"; the unheard part of a talked-over reply crossed out after "not heard:") and the agent's trace, folded. An ended operator session leads to the sign-in page, which says so. The console has no thread view: a conversation is visible only through its action requests (plan, known gaps). The operator token lives in `sessionStorage` under its own key.
- Not found and unexpected errors have their own pages (`app/not-found.tsx`, `app/error.tsx`).
- `lib/api.ts` and `lib/operator.ts` types and requests, `lib/sse.ts` the SSE parser (fetch body, any line ending, split chunks), `lib/turnStream.ts` send-and-follow with reconnects (`Last-Event-ID`, exponential backoff to 8 seconds, `Retry-After`), `lib/chatState.ts` the reducer from events to screen state.
- Storage: the token, thread and the unanswered message in `sessionStorage` only (ADR 0001). After a reload the unanswered message is sent again with its original `client_message_id`, which attaches to the same turn.
- Why `fetch`, not `EventSource`: `EventSource` cannot send the `Authorization` header (ADR 0001), only makes GET requests, and sends `Last-Event-ID` only on its own automatic reconnects. With `fetch` the token goes in the header, the message POST itself streams, and the client decides how and where to reconnect.
- Accessibility (target WCAG 2.2 AA): the transcript is an `aria-live` log that announces finished messages, not every streamed fragment; statuses are words, with colour and icon only repeating them; keyboard-only use with visible focus; controls of at least 44 by 44 pixels on touch screens; reduced motion respected; no horizontal scrolling from 360 pixels. The end-to-end test fails on a serious or critical axe violation on the main screens.

## Evaluation harness

`northwind_api.evaluation` (milestone C) runs scripted scenarios from `evals/agent/` through the API in process, the same turn code as production, and checks what happened in code: the tools called, the action requests and their final status, reply kinds, citations and the backoffice state afterwards. Real-model runs use their own databases (`northwind_eval`, and `northwind_eval_injected` with documents carrying hidden instructions), so the development data and the real knowledge base are never touched. The same scenarios run in CI with a scripted model. Method and results: [evaluation.md](evaluation.md).

## Observability

Every service calls `northwind_observability.telemetry.configure_telemetry` and `configure_logging` at startup: one tracer and one meter provider per process, exporting over OTLP/HTTP to `OTEL_EXPORTER_OTLP_ENDPOINT` (the collector), and JSON logs with trace and span IDs, with email addresses, phone numbers, tokens and credentials in URLs masked. Without an endpoint, telemetry is recorded and dropped.

- **Traces.** One per customer turn: the request, `agent.turn`, a span per graph node, `chat <model>` per model call (provider, tokens, cached tokens, cost in `northwind.cost_usd`), `execute_tool <name>`, `retrieval`, the backoffice call and the backoffice's own spans (trace context in the request headers), and the database calls (psycopg instrumentation). A takeover in another process and the worker's handling of an outbox event join the same trace through stored trace context. No span or log carries message text, tool arguments or tokens.
- **Metrics** (`northwind_observability.metrics`, Prometheus names in brackets): HTTP rate, errors and latency per route (`http_server_request_duration_seconds`); turns by outcome, turn duration and time to first token (`agent_turns_total`, `agent_turn_duration_seconds`, `agent_time_to_first_token_seconds`); model calls, tokens and cost; tool calls and duration; retries, breaker state and refusals; every fallback and degraded mode in one counter (`degraded_events_total{mode}`); rate-limit and kill-switch refusals and today's spending; outbox and stream depth, worker events, dead letters, pending action requests, cleanup counts; injected faults (backoffice).
- **Dashboards and alerts** in `deploy/observability/`: services, agent turns, reliability; alert rules for degraded modes, 5xx rate, model errors, open breakers, retries, spending, the kill switch, the outbox backlog, dead letters, and the SLO burn rates (`rules/slo.yml`). A unit test checks that every metric they name exists.
- **Latency breakdown (milestone E).** `chat` spans also record reasoning tokens, a `first_chunk` event at the first output and the number of tool calls returned; `agent.turn` records `northwind.turn.time_to_first_text_ms`; retrieval has a child span for the query embedding. `evals/latency/breakdown.py` saves a run's traces and splits each turn's wait into model calls, tools, retrieval and our own code (`results/latency/README.md`).
- **SLOs:** 99% of turns end with the agent's reply, and 95% show reply text within 12 seconds, over 7 days, set from measured runs by a pre-registered rule (52 s in D, 12 s from the milestone E baseline; `results/slo/README.md`). Provisional: the F load test used the scripted model, so it measured our own overhead, not the model's; it added two overhead targets (decision 42): 0.25 s p95 to accept a message and 5.5 s p95 of our own time to first reply text, at the sustainable 80 customers (`results/load/README.md`).
- **Open streams** (`api_streams_open`, milestone F): event streams open per API process, the metric the cloud plan scales on (ADR 0010).

## Reliability

`agent_core.resilience` holds the turn deadline (a context variable set by `turns.run`), the retry policy and the circuit breaker. [ADR 0008](adr/0008-observability-and-reliability.md) has the reasons.

| Dependency | Timeout | Retries | Breaker | When it fails |
|---|---|---|---|---|
| Backoffice | `BACKOFFICE_TIMEOUT_SECONDS` per attempt, shortened to the turn's time left | Up to 2: timeouts, connection errors, 502/503/504, 429 with Retry-After; same idempotency key; never a 4xx | `backoffice`, one per process | The tool result says unavailable and already retried; the graph records a handoff in code |
| Chat model | `AGENT_MODEL_TIMEOUT_SECONDS`, shortened likewise | With no fallback, `AGENT_MODEL_MAX_RETRIES` (1) on transient errors before any reply text; SDK retries off | `model:<name>` | The fallback model (`agent_core.router`), only if one passed the safety suite; none has |
| Query embeddings | 5 s, shortened likewise | None (SDK retries off) | `embeddings` | Keyword retrieval |
| Redis (limits) | The client's | None | None | Rate limits and budgets let requests through (counted); the kill switch refuses model calls |

**Limits** (`northwind_api.limits`): token buckets for demo sessions per client IP and messages per session (429 with Retry-After), token budgets per session and per IP per day, checked before a turn and before every model call, and a daily spending kill switch that fails closed. `northwind-api spending pause|resume|status` controls it by hand.

## Worker

`northwind-worker run` builds the API's own resources (`northwind_api.main.resources`) and runs:

- **The outbox relay.** `northwind_api.outbox.add` stages an event in the transaction of the change (customer-visible action request statuses). The relay publishes unpublished rows to `jobs:<topic>` (`FOR UPDATE SKIP LOCKED`, marked only after XADD), and requeues rows published over 5 minutes ago that no consumer finished, so a lost Redis loses no event.
- **Consumers.** Redis Streams consumer group `notifications`: the effect (a simulated email in `notification_deliveries`, and a `messages.changed` thread event) and a `processed_events` row commit together, then XACK; entries idle over 60 s are claimed by another consumer; after 5 deliveries an entry goes to `jobs:dead`.
- **Liveness** (`--health-port`, milestone F): `GET /healthz` on its own small server answers 503 when a loop has been silent for longer than its interval plus 300 s, so Kubernetes restarts a stuck worker; a down database is not a reason to restart it.
- **Jobs**, each under a Postgres advisory lock so that one worker runs it at a time: expiring overdue action requests (every minute); the sweeper (every 30 s), which takes over turns whose lease expired and starts authorized requests on idle threads; retention (hourly, `northwind_api.retention`): sessions a day after expiry, demo users 7 days after their last session (deleted, or reduced to their action requests and audit trail), orphaned sandboxes, old outbox records.

## Health versus readiness

| Endpoint | Question | Checks | Fails when |
|---|---|---|---|
| `GET /healthz` (liveness) | Is the process working? | Nothing beyond responding | The process is stuck or dead |
| `GET /readyz` (readiness) | Should this instance receive traffic now? | Postgres (`SELECT 1`) and Redis (`PING`), concurrently, each bounded by `READINESS_TIMEOUT_SECONDS` | Either dependency fails or is too slow (503) |

Kubernetes restarts a pod whose liveness probe fails (API: every 10 s, 3 failures), and stops sending traffic to a pod whose readiness probe fails (every 5 s, 3 failures, so about 15 s). Game day 2 showed the risk: a Redis outage longer than that would take every API pod out of service at once, though reads still work; recorded in the plan's known gaps. Liveness must not check dependencies. If it checked Postgres, a database outage would make every API pod fail liveness at once; Kubernetes would restart them all, repeatedly, which cannot fix the database, drops in-flight requests and delays recovery when the database returns. With dependencies only in readiness, the pods stay up, stop receiving traffic while Postgres is down, and become ready again as soon as it returns.

A failing readiness response keeps the readiness shape (`{"status": "not_ready", "checks": {...}}`) rather than the error envelope, because probes read only the status code and an operator needs to see which dependency failed. Failure details are logged, not returned.

## Database

The schema is owned by Alembic migrations (`services/api/migrations`); the ORM models in `northwind_api.models` mirror it, and a test fails if they drift apart. Migration `0001` enables the `vector` extension and creates the tables below; `0002` adds the knowledge tables (see Knowledge component); `0003` links demo users to their sandbox; `0004` adds agent turns, reply fields on messages and handoff requests; `0005` turn leases; `0006` action requests, the audit log and its append-only trigger, and links from messages to requests; `0007` the proposing tool call and the static policy rule on requests; `0008` action turns; `0009` the operator summary and evidence; `0010` turn cost and trace context; `0011` the outbox and notifications; `0012` the retention marker; `0013` the message channel, what was heard, and voice grants.

| Table | Holds | Key constraints |
|---|---|---|
| `users` | Demo customers and operators | Role is `demo_customer` or `operator`. Operators have an email and password hash; demo customers have neither. Emails are lowercase and unique. A demo customer has a `backoffice_account_id` (unique) and `sandbox_scenario`, both set or both null; operators have neither. Demo users created before M5 have none. |
| `sessions` | Login sessions | Stores only the 32-byte SHA-256 hash of the bearer token, unique. Expiry and revocation timestamps. |
| `threads` | Conversations, each owned by one user | Title at most 200 characters. Indexed by owner and last update. |
| `messages` | Messages in a thread | `(thread_id, client_message_id)` unique, for idempotent retries. A customer message must have a `client_message_id`; assistant messages have none. Content must not be empty. Only assistant messages have `kind` (one of the reply kinds or `apology`), `citations` (JSONB), `model` and non-negative token counts. `action_request_id` links a message to the request it proposes or reports on. `channel` is `text` or `voice`; only voice replies have `spoken_content` (what the customer heard, a prefix of `content`) and `interrupted`, NULL until reported, which counts as not heard. |
| `voice_grants` | The voice worker's credential for one call | Only the 32-byte SHA-256 hash of the token, unique; the session and thread it acts for; the room; expiry (never past the session) and revocation. |
| `agent_turns` | One agent run per customer message, or one action run | `trigger` `message` (with a unique `user_message_id`) or `action` (with an `action_request_id`); status `running`, `completed` or `failed`, with `finished_at` set exactly when not running; at most one running turn per thread (partial unique index); lease owner, expiry and attempt; links to the resumed-outcome and reply messages. |
| `action_requests` | Writes waiting for the customer or an operator, and their outcome | Status from the state machine; action from a fixed list; `credit_cents` exactly for credits; one `proposed` per thread (partial unique index); `(thread_id, tool_call_id)` unique; the proposing and confirming turns; expiry; operator and note; the backoffice's answer. |
| `audit_events` | Append-only history of each request | Identity primary key (the order is the record); event and actor type from fixed lists; a user for customer and operator events only; a trigger refuses `UPDATE` and `DELETE`. |
| `handoff_requests` | Requests for a human colleague | Reason from a fixed list; summary 1 to 1,000 characters; `(thread_id, tool_call_id)` unique, so a resumed run records one case. |

Conventions: UUID primary keys generated in Python; `timestamptz` columns defaulting to the database clock; enumerations stored as strings with CHECK constraints (not native Postgres ENUM types, which are harder to change in migrations); deterministic constraint names. Deleting a user deletes their sessions, threads and messages. The schema stays compatible with Postgres 17 (decision 25).

## Authentication and authorization

Decision and trade-offs: [ADR 0001](adr/0001-session-tokens-and-cross-origin-auth.md).

| Role | How a session starts | Default lifetime |
|---|---|---|
| `demo_customer` | `POST /v1/sessions/demo`, no credentials: creates a new user with its own backoffice sandbox each time | 2 hours |
| `operator` | `POST /v1/sessions/operator` with email and password; accounts are created only by the CLI (`northwind-api create-operator`), there is no signup endpoint | 8 hours |

- **Token.** The response to session creation contains a random token, shown only once. The client sends it as `Authorization: Bearer <token>`. The database stores only the token's SHA-256 hash.
- **Every authenticated request.** One indexed query finds the session by token hash. It must be unrevoked and unexpired (compared with the database clock), and is joined to the user for the role. Any failure returns the same 401 with `WWW-Authenticate: Bearer`.
- **Identity.** The customer or operator identity always comes from this server-side lookup, never from request bodies.
- **Logout.** `DELETE /v1/sessions/current` revokes the session; the token stops working at once.
- **Operator login.** Emails are compared lowercase. An unknown email still costs one Argon2 verification against a dummy hash, so response times do not reveal which accounts exist; unknown email and wrong password return the same 401. Argon2 runs in a worker thread so it does not block the event loop.
- **Roles.** Route dependencies check roles (`require_role`) and return 403 for the wrong role. Ownership checks (which threads a customer may see) live in the data-access layer. `/v1/operator/*` is operator-only; confirming or declining a request is customer-only and owner-only, so an operator cannot confirm on a customer's behalf.
- **CORS.** Only origins listed in `CORS_ALLOWED_ORIGINS` (validated, never `*`); no credentials mode.
- **What is never logged.** Tokens, the `Authorization` header, passwords and secret settings. A test sends invalid tokens, a crashing authenticated request and a failed login with every logger at DEBUG, and checks that none of these values appear.

- **Voice grants.** A credential of its own kind, not a session: valid only for posting messages to its one thread, reading that thread's events and reporting what was spoken, until the call ends or its time runs out. It acts as the session it came from, so identity, limits and budgets are the customer's. See [Voice](#voice).

### Demo sessions and sandboxes

Every demo session gets its own backoffice sandbox account (decision 29), so customers never share data and every demo starts from a known scenario. `POST /v1/sessions/demo` takes an optional body `{"scenario": "evening_disconnects"}`:

1. The API fetches the scenario list from the backoffice (`GET /v1/admin/scenarios`, provisioner token). A named scenario must be on the list (otherwise 422 `unknown_scenario`, naming the valid ones); without one, a scenario is chosen at random.
2. It provisions the sandbox (`POST /v1/admin/sandboxes`) **before** writing anything. If the backoffice cannot be reached, times out, or answers unexpectedly (including 401/403 from a misconfigured token), the response is 503 `backoffice_unavailable` and nothing is written.
3. It stores the user, with `backoffice_account_id` and `sandbox_scenario`, and the session in one transaction. If that fails, it deletes the sandbox again (best effort; a request cancelled at that moment can leave a sandbox behind for the worker's orphaned-sandbox job).

The account ID is server-side state: it is never returned to the client, and from M5 it is the only source of the customer's identity for the agent's tools. The response and `GET /v1/me` show the scenario name. Demo session creation is rate-limited per client IP. Sandboxes are deleted by retention, with their user or as orphans (see [Worker](#worker)).

## Deployment

Milestone F; design, cloud plan and risks in [ADR 0010](adr/0010-deployment-and-cloud-plan.md), procedures in [deployment.md](deployment.md) and [operations.md](operations.md).

- **Images.** One per service. Python services: uv builds the virtual environment (`uv sync --frozen --no-dev --package <service> --no-editable`) in a build stage; the final stage is `python:3.12-slim` with only that environment, no uv or pip, user 10001. Frontend: the Next.js standalone output on distroless Node.js, user 65532, with the API's browser-facing address as a build argument. Base images pinned by digest. Each image is tagged with the commit it was built from and carries it as the label `org.opencontainers.image.revision`; `cluster.sh images` refuses a dirty working tree, and `deploy.sh` deploys one commit's tag, so a rollback returns to the previous code. CI builds all five and fails on a fixable HIGH or CRITICAL vulnerability (Trivy).
- **Cluster.** k3d, one k3s node capped at 5 GiB, every port on 127.0.0.1 (ingress 8080, Kubernetes API 6550, LiveKit media 7881/tcp and 7882/udp). Traefik routes `app.`, `api.`, `grafana.` and `livekit.northwind.localhost`. Pod Security "restricted" is enforced on the namespace: non-root, read-only root filesystem, no capabilities, RuntimeDefault seccomp; service-link environment variables are off.
- **Order.** `deploy/k8s/deploy.sh`: namespace, Secrets from `.env` (`create_secrets.py`, one per service, values never printed), settings and data layer, the `migrate` Job (both Alembic upgrades, the checkpoint tables), the `setup` Job (knowledge base, operator account), then the applications. Applications never migrate.
- **API shutdown.** preStop sleeps 5 s so the ingress drops the pod; uvicorn gives open responses 10 s; running turns get `SHUTDOWN_GRACE_SECONDS` (20 s) and then release their leases so another pod takes them over at once; grace period 45 s; rolling updates with `maxUnavailable: 0`. Game day 3 ran it under load.
- **Scaling.** The API's autoscaler: 2-3 replicas at 70% of a 500m CPU request, measured by the load test; a PodDisruptionBudget keeps one replica. The cloud plan scales on open streams instead.
- **Network policies.** Default deny for ingress and egress, then each path explicitly: DNS; the ingress to the frontend, API, Grafana and LiveKit; API and worker to Postgres, Redis and the backoffice; backoffice to Postgres and Redis; telemetry to the collector; the voice worker to the API and LiveKit; HTTPS to the internet (the model provider) only for the API, the worker and the voice worker, with private address ranges excluded; the Jobs reach only the database. `deploy/k8s/check-network-policies.sh` tests 38 allowed and denied paths, one of them from a pod in another namespace.
- **Evidence.** Load test: `results/load/`. Game days (pod loss, dependency failure, rolling update): `docs/game-days/`, with `evals/gameday/check_integrity.py` proving that every executed action request has exactly one side effect.
