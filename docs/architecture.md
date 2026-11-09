# Architecture

What exists now, how a request moves through it, and what is planned. The target design and the reasons behind it are in [implementation-plan.md](implementation-plan.md); this document describes the code as built.

## Components

| Component | Status | Role |
|---|---|---|
| `services/api` | Exists (M2, agent turns M5, streaming A) | FastAPI service: health and readiness, sessions with a backoffice sandbox per demo session, threads, and messages that each run one agent turn in the background, streamed as Server-Sent Events, with turn leases for takeover. |
| PostgreSQL 18 + pgvector | Exists (local Compose, CI service) | Durable record: users, sessions, threads, messages, turns and their leases; knowledge documents, chunks and embeddings. |
| Redis 8 | Exists (local Compose, CI service) | API: turn event buffers for resumable streams (disposable). Backoffice: fault-injection rules, only when enabled. |
| `packages/agent_core` | Exists (M5) | LangGraph agent graph with the Postgres checkpointer, typed backoffice client, tools, identity injection and the policy gate (see [Agent core](#agent-core)). [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md) |
| `packages/knowledge` | Exists (M4) | Knowledge base loading and consistency check, chunking, embeddings, incremental ingestion, keyword, vector and hybrid retrieval. No HTTP code. |
| `services/backoffice` | Exists (M3) | Simulated business systems behind a service-token API: reads, idempotent writes with hard limits, sandbox scenarios, fault injection. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) |
| `services/worker` | Planned (milestone D) | Runs ingestion (code in `packages/knowledge`), outbox, online evaluation. |
| `services/voice` | Planned (milestone E) | LiveKit Agents worker. |
| `frontend` | Exists (customer view, A); operator console planned (B) | Next.js and TypeScript: landing page and streaming chat (see [Frontend](#frontend)). |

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
| `POST /v1/accounts/{id}/credits` `{amount_cents, invoice_id, reason_code, note}` | `credits.issue` | 201 credit |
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

The client never retries (ADR 0002: a 4xx must not be retried; the M10 policy decides about timeouts and 5xx) and reports whether a write was a replay (`Idempotent-Replayed`).

### Sandbox scenarios

`northwind_backoffice.scenarios.build(scenario, now, prices)` is a pure function: its random generator is seeded with the scenario name, so the same inputs always give the same data, and unit tests check scenarios without a database. Provisioning takes `now` from the database clock, the same clock the business rules use. Each sandbox gets its own service area, 14 days of slots (08:00-12:00 and 13:00-17:00 local, two seats each) and three monthly invoices (the newest open).

| Scenario | Adds |
|---|---|
| `area_outage` | An active outage in the area, started 3 hours ago, and a resolved one from last week; the modem dropped when the outage began |
| `evening_disconnects` | 2-4 short disconnects every evening between 19:00 and 23:00 local time for the last 14 days |
| `near_credit_limit` | $90 of credits in the last 30 days, $10 below the default rolling limit |
| `billing_question` | A $49 one-off "Professional installation" line on the latest invoice |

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
| `credits` | Service credits linked to an invoice | Composite foreign key `(invoice_id, account_id)`: a credit can only attach to its own account's invoice; positive amount; reason code |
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

`packages/agent_core` holds the agent; it has no HTTP server code and is shared by the API (and, from M11, the voice worker). One customer message is one run of a LangGraph graph (`agent_core.graph`), a small explicit state machine whose state is checkpointed in Postgres.

### Graph

```mermaid
flowchart LR
  START --> prepare --> agent
  agent -- "tool calls" --> policy_gate --> tools --> agent
  agent -- "respond, plain text or limit reached" --> finalize --> END
```

| Node | Does |
|---|---|
| `prepare` | Resets this turn's counters, sources and write keys; remembers where the turn starts |
| `agent` | Calls the chat model with the versioned system prompt (`agent_core/prompts/system_v1.md`), the history window and all tools; the model must call a tool (`tool_choice="any"`). On the last allowed call only `respond` is offered, and forced |
| `policy_gate` | Validates every tool call's arguments, applies the policy in code and assigns each allowed write its idempotency key. Blocked and invalid calls get their result here and never reach `tools`. M7 adds the approval interrupt in this node |
| `tools` | Runs the allowed calls in order, with the session's account from the run context |
| `finalize` | Validates the reply, keeps only citations of sections retrieved in this turn, and closes every open tool call so the next turn's history is valid |

The run context (`AgentContext`: thread ID, account ID, backoffice client, knowledge search, handoff recorder) is passed with LangGraph's `context=` argument to `ainvoke`: available to every node, never stored in the checkpoint. Verified against `langgraph` 1.2.20 (`StateGraph(state, context_schema=...)`, nodes taking `runtime: Runtime[AgentContext]`).

**Limits.** At most 6 model calls per turn (5 tool rounds and a forced reply; `AgentLimits.max_model_calls`), LangGraph's `recursion_limit` as a backstop, and an output-token cap per call set on the model (`AGENT_MAX_OUTPUT_TOKENS`, default 2,000, reasoning included). A model that ignores the forced reply ends the turn with `stop_reason="iteration_limit"` and no reply.

**Reply.** `respond` carries `reply` (text), `kind` (`answer`, `clarifying_question`, `no_information`, `action_result`, `approval_pending`, `handoff`) and `citations` (`document_id`, `section_slug`). Citations of sections not returned by `search_knowledge` in the same turn are dropped. `kind` makes the three ways a turn can end (answer, ask, say it does not know) testable without parsing text.

### Checkpointer and durability

The checkpointer is `AsyncPostgresSaver` from `langgraph-checkpoint-postgres` 3.2.0 on its own psycopg pool (`agent_core.checkpoints.open_pool`: autocommit, dict rows, no prepared statements), as decision 26 recorded. The LangGraph thread ID is the API thread ID. Its four tables (`checkpoints`, `checkpoint_blobs`, `checkpoint_writes`, `checkpoint_migrations`) live in a schema of their own, `agent_checkpoints`, chosen through the pool's `search_path`; the library creates them without a schema prefix, and Alembic only manages `public`, so `alembic check` never sees them. `setup_checkpoints` creates the schema and runs the library's migrations; it is a deployment step after `alembic upgrade head`, safe to repeat, and not run at app startup (replicas would race on the DDL, and the app's role should not need DDL rights).

Every run uses durability `"sync"`: each step's checkpoint is committed before the next step starts. LangGraph's other modes would lose the checkpoint holding the gate's keys if the process died during a write: `"exit"` saves only when the run ends (including on an error), `"async"` may still be writing. The crash test below proves the difference.

### History: checkpoint and messages

The checkpoint holds the agent's working state: every message of the thread, including tool calls and results, plus per-turn bookkeeping. The API's `messages` table is the user-visible record: what the customer said and was told, with citations and token usage. They are written separately: the checkpoint by LangGraph during the run, the messages table by the API after it.

What the model receives is a bounded window over the checkpoint (`agent_core.history.window`): the current turn in full, the previous 6 turns in full, older turns reduced to the customer's message and the agent's reply (tool traffic dropped), then the oldest turns dropped while the estimate exceeds 24,000 tokens (four characters per token). Cuts fall only on turn boundaries, so a tool result never arrives without its call. No model writes summaries: the compaction is deterministic and free. A 40-turn scripted conversation tests it.

### Tests without a model

`agent_core.testing.ScriptedChatModel` plays the model from a script: fixed responses, responses computed from what the model received (to use an ID a tool returned), slow responses or exceptions. CI and the normal test suite never call a real model. The graph tests cover routing, the iteration limit, the three ways a turn ends, citation filtering, history, arguments the model must not use, business-rule rejections, an unavailable backoffice, injected instructions, and crash and resume.

**Crash and resume.** The model asks for a $5 credit; the tools node sends it; the process dies, either after the backoffice committed the credit or before the request left. A new pool and checkpointer (a restarted process) resumes the thread from its last checkpoint without asking the model again. The backoffice receives the same `Idempotency-Key` both times and holds exactly one credit: after a commit it replays its stored response, before the send it executes for the first time. The test runs twice: with an exception in this process, and with a child process that ends with `os._exit` in the middle of the request (no exception handling, nothing saved on the way out). Mutation checks (2026-11-09, `uv run pytest packages/agent_core`): random keys fail both crash variants (5 tests in all); durability `"exit"` passes the exception variant but fails both process-kill variants, which is why the process-kill test exists.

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
| `book_appointment`, `reschedule_appointment`, `cancel_appointment`, `issue_credit`, `change_plan` | write | The changed record |
| `request_human_handoff` | write | A case reference (stored by the API; no live routing yet) |
| `respond` | final | Ends the turn with the structured reply: text, kind, citations |

Every result is wrapped as `<tool_result name status>` and marked as data in the system prompt. Document text cannot close its own block: `</document` and `</tool_result` inside it are neutralised. Result statuses: `ok`, `rejected` (a business rule, with its code), `unavailable` (for writes: outcome unknown), `approval_required`, `invalid_arguments` (field names only, never the submitted values).

### Policy gate

`agent_core.gate.review` runs in code before every write, after argument validation, whatever the model was told. It fails closed: if it cannot read what it needs from the backoffice, the call does not run.

| Rule (`agent_core.policy`) | Result |
|---|---|
| Credit above $10 | `approval_required`, not executed |
| Credit that brings this conversation's credits above $10 (split credits count as one) | `approval_required`, not executed |
| Plan change to a cheaper plan | `approval_required`, not executed |
| Anything else | runs; the backoffice's hard limits still apply |

In M5 an action that needs approval is never executed: the model is told to say that a colleague will review it. M7 replaces this branch with a LangGraph interrupt and an operator decision, and extends the combined-credit rule from one conversation to related problems within a time window.

### Idempotency keys

A write's key is `uuid5(namespace, "<thread_id>:<tool_call_id>")` (`agent_core.gate.idempotency_key`). Both IDs are in the checkpoint before the tool runs, so a tool node that runs again after a crash sends the same key and the backoffice replays its stored response (ADR 0002): one side effect. Keys are never generated randomly at execution time. If the model repeats the same write with the same arguments in one turn, typically after an `unavailable` result, it gets the first call's key, so a retry replays instead of issuing a second credit.

Mutation checks (2026-11-09, `uv run pytest packages/agent_core`): letting tools accept and use a model-supplied `account_id` fails 32 tests; bypassing the gate fails 5; generating keys randomly fails 3.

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
| Users, sessions | `services/api` | Postgres | Demo users are created per demo session, each linked to its own backoffice sandbox; expired rows and their sandboxes are not yet deleted (M10). |
| Threads, messages | `services/api` | Postgres | A thread belongs to the customer who created it. Operators can read all threads. Agent messages carry kind, citations, model and tokens. |
| Agent turns, handoff requests | `services/api` | Postgres | One turn record per customer message, with its lease (owner, expiry, attempt); handoff cases recorded by the agent, no routing yet. |
| Agent checkpoints | `packages/agent_core`, written by the API process | Postgres (API database, schema `agent_checkpoints`) | LangGraph's working state per thread, including tool calls. Created by `setup-checkpoints`, outside Alembic. |
| Turn event buffers | `services/api` | Redis (`turn-events:<turn_id>`) | Streams of a turn's events for reconnecting clients; expire 10 minutes after the last event, 2 minutes after the turn ends. Losing them falls back to the stored messages. |
| Accounts, plans, devices, outages, appointments, billing, idempotency keys | `services/backoffice` | Postgres (`northwind_backoffice`) | Separate database; the API reads it only through the backoffice HTTP API (ADR 0002). |
| Fault-injection rules and counters | `services/backoffice` | Redis (`backoffice:faults:*`) | Only when fault injection is enabled; disposable. |
| Knowledge documents, chunks, embeddings | `packages/knowledge` | Postgres (API database, `kb_*` tables) | Rebuilt from `knowledge_base/` by ingestion; the files in Git are the source. |

## Threads and idempotent messages

Customers create threads and post messages; operators can list and read every thread and its turn events but cannot write (403) until operator actions arrive in milestone B. Each new message runs one agent turn (see [Agent turns](#agent-turns)).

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

Buffer lifetime and loss: a buffer expires 10 minutes after its last event (`STREAM_BUFFER_TTL_SECONDS`) and 2 minutes after the turn ends. If it is missing, or its first event is neither `turn.started` nor `turn.restarted` (Redis lost the beginning), the reader falls back to Postgres: it polls the turn every second and sends one `turn.completed` (ID `pg-final`) with the stored messages. A failed Redis write is logged and the turn carries on.

## Turn leases

[ADR 0005](adr/0005-streaming-and-turn-leases.md). A running turn has a lease in its `agent_turns` row: `lease_owner` (host, process ID and a random suffix), `lease_expires_at` and `attempt`, compared with the database clock only (`leases.py`).

- **Held and renewed.** The first lease is taken with the message. A heartbeat renews it every third of `TURN_LEASE_SECONDS` (15). A process that cannot renew for half the lease time cancels its own turn, so it has stopped before the lease can expire.
- **Taken over.** Any request about a running turn with an expired lease (a reconnecting reader, also while it waits; a retried message; the thread's next message) runs one `UPDATE ... SET attempt = attempt + 1 ... WHERE lease_expires_at < now() RETURNING attempt`. Of several requests, Postgres lets exactly one change the row. The winner publishes `turn.restarted` and runs the turn: the checkpointed run of this message continues (its `HumanMessage` has the API message ID), a run that had finished has its outcome stored, a run that never started starts.
- **Fenced.** Only the current attempt can store the outcome: the final `UPDATE` matches `attempt`, otherwise everything is rolled back. Before every write, the tools node awaits `AgentContext.before_write`, which checks the lease. A write that had been sent before the crash is resent with its idempotency key and replayed by the backoffice: one side effect.
- **Bounded.** After three attempts, or three turn timeouts after the start, the turn ends with the apology (`error_code` `abandoned`).

How the lease prevents two runners: to run a turn, a process must own its row's lease; owning it requires an expired lease and a successful atomic update; the previous owner stops itself before its lease can expire; and anything a late process still tries (store a reply, send a write) is checked against the current attempt first.

Graceful shutdown: uvicorn stops accepting connections and waits for open responses up to `--timeout-graceful-shutdown`; then the lifespan refuses new turns, waits up to `SHUTDOWN_GRACE_SECONDS` (20) for running ones, cancels the rest and sets their leases to expire now, so another process can take them over immediately.

## Frontend

`frontend/`: Next.js 16 (App Router) and TypeScript (strict), pnpm, ESLint (`eslint-config-next`), Vitest with Testing Library for unit and component tests, Playwright for one end-to-end test. Plain CSS modules; no UI library.

- `/`: what the demo is, a scenario choice (one per backoffice sandbox scenario, or random) and a note that all data is fictional. Starting creates a demo session and a thread.
- `/chat`: the conversation. Replies stream into a draft with the activity label and a caret; the stored reply replaces it; sources fold out under a reply; `approval_pending` and `handoff` replies are marked "A colleague needs to review this" / "Passed to a colleague"; reconnecting and error states with retry.
- `lib/api.ts` types and requests, `lib/sse.ts` the SSE parser (fetch body, any line ending, split chunks), `lib/turnStream.ts` send-and-follow with reconnects (`Last-Event-ID`, exponential backoff to 8 seconds, `Retry-After`), `lib/chatState.ts` the reducer from events to screen state.
- Storage: the token, thread and the unanswered message in `sessionStorage` only (ADR 0001). After a reload the unanswered message is sent again with its original `client_message_id`, which attaches to the same turn.
- Why `fetch`, not `EventSource`: `EventSource` cannot send the `Authorization` header (ADR 0001), only makes GET requests, and sends `Last-Event-ID` only on its own automatic reconnects. With `fetch` the token goes in the header, the message POST itself streams, and the client decides how and where to reconnect.
- Accessibility: the transcript is an `aria-live` log that announces finished messages, not every streamed fragment; keyboard-only use with visible focus; reduced motion respected; works at 390 pixels wide without horizontal scrolling.

## Health versus readiness

| Endpoint | Question | Checks | Fails when |
|---|---|---|---|
| `GET /healthz` (liveness) | Is the process working? | Nothing beyond responding | The process is stuck or dead |
| `GET /readyz` (readiness) | Should this instance receive traffic now? | Postgres (`SELECT 1`) and Redis (`PING`), concurrently, each bounded by `READINESS_TIMEOUT_SECONDS` | Either dependency fails or is too slow (503) |

Kubernetes (M12) restarts a pod whose liveness probe fails, and stops sending traffic to a pod whose readiness probe fails. Liveness must not check dependencies. If it checked Postgres, a database outage would make every API pod fail liveness at once; Kubernetes would restart them all, repeatedly, which cannot fix the database, drops in-flight requests and delays recovery when the database returns. With dependencies only in readiness, the pods stay up, stop receiving traffic while Postgres is down, and become ready again as soon as it returns.

A failing readiness response keeps the readiness shape (`{"status": "not_ready", "checks": {...}}`) rather than the error envelope, because probes read only the status code and an operator needs to see which dependency failed. Failure details are logged, not returned.

## Database

The schema is owned by Alembic migrations (`services/api/migrations`); the ORM models in `northwind_api.models` mirror it, and a test fails if they drift apart. Migration `0001` enables the `vector` extension and creates the tables below; `0002` adds the knowledge tables (see Knowledge component); `0003` links demo users to their sandbox; `0004` adds agent turns, reply fields on messages and handoff requests.

| Table | Holds | Key constraints |
|---|---|---|
| `users` | Demo customers and operators | Role is `demo_customer` or `operator`. Operators have an email and password hash; demo customers have neither. Emails are lowercase and unique. A demo customer has a `backoffice_account_id` (unique) and `sandbox_scenario`, both set or both null; operators have neither. Demo users created before M5 have none. |
| `sessions` | Login sessions | Stores only the 32-byte SHA-256 hash of the bearer token, unique. Expiry and revocation timestamps. |
| `threads` | Conversations, each owned by one user | Title at most 200 characters. Indexed by owner and last update. |
| `messages` | Messages in a thread | `(thread_id, client_message_id)` unique, for idempotent retries. A customer message must have a `client_message_id`; assistant messages have none. Content must not be empty. Only assistant messages have `kind` (one of the reply kinds or `apology`), `citations` (JSONB), `model` and non-negative token counts. |
| `agent_turns` | One agent run per customer message | `user_message_id` unique; status `running`, `completed` or `failed`, with `finished_at` set exactly when not running; at most one running turn per thread (partial unique index); links to the resumed-outcome and reply messages. |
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
- **Roles.** Route dependencies check roles (`require_role`) and return 403 for the wrong role. Ownership checks (which threads a customer may see) live in the data-access layer.
- **CORS.** Only origins listed in `CORS_ALLOWED_ORIGINS` (validated, never `*`); no credentials mode.
- **What is never logged.** Tokens, the `Authorization` header, passwords and secret settings. A test sends invalid tokens, a crashing authenticated request and a failed login with every logger at DEBUG, and checks that none of these values appear.

### Demo sessions and sandboxes

Every demo session gets its own backoffice sandbox account (decision 29), so customers never share data and every demo starts from a known scenario. `POST /v1/sessions/demo` takes an optional body `{"scenario": "evening_disconnects"}`:

1. The API fetches the scenario list from the backoffice (`GET /v1/admin/scenarios`, provisioner token). A named scenario must be on the list (otherwise 422 `unknown_scenario`, naming the valid ones); without one, a scenario is chosen at random.
2. It provisions the sandbox (`POST /v1/admin/sandboxes`) **before** writing anything. If the backoffice cannot be reached, times out, or answers unexpectedly (including 401/403 from a misconfigured token), the response is 503 `backoffice_unavailable` and nothing is written.
3. It stores the user, with `backoffice_account_id` and `sandbox_scenario`, and the session in one transaction. If that fails, it deletes the sandbox again (best effort; a request cancelled at that moment can leave a sandbox behind for the M10 cleanup).

The account ID is server-side state: it is never returned to the client, and from M5 it is the only source of the customer's identity for the agent's tools. The response and `GET /v1/me` show the scenario name. Sandboxes of expired sessions are not yet deleted (M10).
