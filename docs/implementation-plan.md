# Implementation plan

Living source of truth for scope, decisions and progress. Updated at the end of every milestone.

Last updated: 2026-11-16 (milestone D recorded complete; milestone E started).

## 1. Scope

Northwind Fiber Support Agent is a support agent for a fictional regional internet provider. Customers use text chat or real-time voice. The agent:

- diagnoses connectivity problems from a knowledge base of troubleshooting guides, plan terms and policies (retrieval with citations)
- answers account and billing questions using backoffice data (tool calling)
- reschedules technician appointments
- issues service credits and changes plans, requiring human approval above policy limits
- hands off to a human operator with a structured case summary

Operators use a console to approve or reject sensitive actions and review conversations. Business systems (accounts, billing, appointments, outage status) are a separate simulated backoffice service with its own database, idempotent write APIs and a fault-injection switch.

The project closes three gaps: owning production agentic systems, real-time conversational and voice AI, and Kubernetes deployment and operations. Evidence matters more than technology count: failure testing, evaluation history and measured results.

**All milestones are required**, including voice (E) and cloud deployment (F). If time runs short, depth is reduced within a milestone (each milestone lists how); no milestone is dropped.

### Non-goals for the MVP

Phone/PSTN calling, multi-tenancy, SSO, payments, self-hosted models or vLLM, fine-tuning, multi-agent architectures, Kafka, service mesh, multi-region, GraphRAG, a large frontend, Java services. File uploads are not needed; knowledge base documents live in the repository.

## 2. Architecture summary

| Component | Responsibility | Owns data |
|---|---|---|
| `services/api` | FastAPI. Auth, threads, SSE streaming with resumable streams, approval endpoints, rate limits and cost budgets, running agent turns. | Threads, messages, sessions, approvals, audit log (Postgres) |
| `packages/agent_core` | LangGraph graph, tools, policy checks, prompts, retrieval client, model client with fallback. No HTTP code. Shared by api and voice. | LangGraph checkpoints (Postgres, via api/voice) |
| `services/voice` | LiveKit Agents worker running `agent_core`. | None of its own |
| `services/worker` | Document ingestion, transactional-outbox processing, online evaluation. | Knowledge chunks, eval results (Postgres) |
| `services/backoffice` | Simulated accounts, billing, appointments, outage status. Idempotency keys, hard business limits, fault injection. | Its own database, `northwind_backoffice` ([ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md)); fault rules in Redis |
| `frontend` | Next.js + TypeScript. Customer chat/voice view and operator console. | None |
| PostgreSQL + pgvector | Source of truth for everything durable. | |
| Redis | Rate limits, stream buffers, Redis Streams job queues, backoffice fault-injection rules. (Idempotency keys live in Postgres, in the same transaction as the write: ADR 0002.) | Nothing irreplaceable |

Durability rule: Postgres is the record. Every queued job originates from an outbox row in Postgres, so Redis Streams can be rebuilt from the outbox. A lost stream buffer degrades resume to replaying persisted messages. Losing Redis loses rate-limit counters and in-flight buffers, never data.

Identity rule: the customer or operator identity always comes from the server-side session, never from model output or tool arguments.

## 3. Technology stack

| Technology | Why | Status |
|---|---|---|
| Python 3.12, uv workspace | One monorepo for services sharing `agent_core`; uv gives fast, locked, reproducible installs. | Confirmed |
| ruff | Single fast tool for lint and format. | Confirmed |
| mypy (strict) | Type checking catches tool-schema and state-shape errors before runtime. | Confirmed |
| pytest | Standard Python test runner; async support via plugin. | Confirmed |
| pre-commit | Runs the same checks locally before commit as CI does. | Confirmed |
| gitleaks | Enforces "no secrets in source control" mechanically: staged changes before each commit, full history in CI. | Confirmed |
| FastAPI | Async, typed request models, native streaming responses. | Confirmed |
| SQLAlchemy 2 (async ORM), Alembic, psycopg 3 | Typed queries; versioned, reversible schema migrations; one Postgres driver shared with the LangGraph checkpointer (decision 26). | Confirmed |
| argon2-cffi | Argon2id password hashing for operator accounts. | Confirmed |
| LangGraph + Postgres checkpointer | Explicit state graph, human-in-the-loop interrupts and durable resume across restarts. With `langchain-core` (provider-neutral chat-model interface) and `langchain-openai`. [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md) | Confirmed |
| PostgreSQL + pgvector | One durable store for relational data, checkpoints and vectors; fewer moving parts than a separate vector DB. | Proposed |
| Redis (Streams) | Low-latency counters and buffers; Streams give consumer groups without running Kafka. In use for turn event buffers (milestone A). | Confirmed |
| LiveKit Agents | Open-source real-time voice agent framework with WebRTC transport: end-of-turn detection, interruption and transcript synchronisation built in. With `livekit-client` in the browser. [ADR 0009](adr/0009-voice-channel.md) | Confirmed |
| Next.js + TypeScript, pnpm | Familiar React framework with first-class Vercel hosting; pnpm for fast, strict installs and supply-chain checks. With Vitest and Testing Library (unit and component tests) and Playwright (one end-to-end test). | Confirmed |
| OpenTelemetry (SDK, Collector), Prometheus, Tempo, Grafana | Vendor-neutral telemetry: one trace per customer turn, metrics, dashboards and alerts as files; local Compose profile. Langfuse deferred (decision 19). [ADR 0008](adr/0008-observability-and-reliability.md) | Confirmed (local stack, D); cloud backends F |
| Docker Compose, kind | Local Postgres/Redis; local Kubernetes identical in shape to the cloud cluster. | Confirmed (Docker Compose); Proposed (kind) |
| OpenTofu | Open-source infrastructure as code; reproducible create and teardown. | Proposed |
| GitHub Actions, GHCR | CI/CD and image registry next to the code. | Proposed |
| k6 | Scriptable load tests with thresholds. | Proposed |

## 4. Decisions

Statuses: Proposed (recommended, not yet confirmed), Confirmed, Open (no recommendation accepted yet). Confirmed decisions with lasting impact get a short ADR in `docs/adr/`.

| # | Decision | Options considered | Recommendation | Status | Settle by |
|---|---|---|---|---|---|
| 1 | Product domain | ISP support; generic e-commerce; banking | ISP support: natural mix of RAG, tools, approvals and voice | Confirmed | M1 |
| 2 | Agent orchestration | LangGraph + Postgres checkpoints; hand-written loop; other agent SDKs | LangGraph 1.2 with the Postgres checkpointer (own pool, schema `agent_checkpoints`, durability `sync`): five nodes (prepare, agent, policy_gate, tools, finalize); identity from the run context only; policy in code. Crash-and-resume proven with a killed process. Amended in B: writes with consequences run in a separate action graph per request, with the interrupts there rather than in `policy_gate` (decision 33). [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md), [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md) | Confirmed | M5, B |
| 3 | Async messaging | Redis Streams + transactional outbox; Kafka; Postgres-only queue | Redis Streams + outbox: reliable without Kafka's operational weight | Confirmed | M1 |
| 4 | Database hosting | A: Neon Free (pgvector) + Redis in-cluster; B: DO Managed Postgres + Redis in-cluster | A (lean); see trade-offs below | Open | F |
| 5 | Backend hosting | A: Vercel + k3s on two Hetzner Cloud servers + OpenTofu + k3s built-in ingress; B: Vercel + DOKS + DO load balancer + OpenTofu | A (lean); see trade-offs below | Open | F |
| 6 | Observability | OpenTelemetry + Grafana Cloud + Langfuse; self-hosted Prometheus/Grafana | OpenTelemetry in every service through `packages/observability`; locally the Collector, Tempo, Prometheus and Grafana (Compose profile, dashboards and rules as files); the cloud backends are chosen in F (no cloud account in D). [ADR 0008](adr/0008-observability-and-reliability.md) | Confirmed (local); Open (cloud backends) | D, F |
| 7 | Voice pipeline | LiveKit Agents, cascaded (STT, LLM, TTS) vs speech-to-speech | Cascaded on LiveKit Agents 1.8.8 (pinned, `services/voice/pyproject.toml`): the worker's `llm_node` posts the transcript to the API and streams its reply, so every rule of the text channel applies; preemptive generation off; a turn ends 1.2 s after the end of speech (measured, `results/voice-latency/README.md`). [ADR 0009](adr/0009-voice-channel.md) | Confirmed | E |
| 8 | Frontend | Next.js + TypeScript, two views; plain React SPA | Next.js 16 (App Router), TypeScript strict, two views (customer view in A, operator console in B); CSS modules, no UI library; Vitest, Testing Library, Playwright | Confirmed | A |
| 9 | LLM providers, embeddings, reranker | Primary + fallback from different providers; embeddings: OpenAI `text-embedding-3-small` or `-large` at several sizes; reranker or none | Embeddings: OpenAI `text-embedding-3-large` at 1536 dimensions, chosen by the pre-registered rule from dev MRR (+0.083 [+0.005, +0.160] over small); held-out did not confirm it (small +0.113 MRR), recorded as an open question; question set version 2 drafted in milestone C and deferred, unreviewed and not run. No reranker in M4. LLMs: primary `gpt-6.1-sol` (OpenAI, reasoning effort low), chosen by the pre-registered smoke-run rule: 15/15 against `gpt-6-luna` 12/15 on the deciding scenarios, both 6/6 on safety; $0.2952 against $0.0132 for 21 conversations (2026-11-09). A smoke test, not an evaluation. Revisited in milestone C by the pre-registered rule (`evals/agent/decision-rules.md`), on deterministic checks and safety only: `gpt-6.1-sol` stays (safety 48/48; quality 75/82 = 0.915 [0.817, 0.988]); `gpt-6-luna` (quality 107/123 = 0.870 [0.772, 0.951]) was not eligible (S2 model-side failures in 2 of 3 repetitions) and missed the quality margin (Luna minus Sol −0.045 [−0.118, +0.020]), at $0.0017 against $0.0338 per resolved conversation, 2026-11-12. [ADR 0007](adr/0007-agent-evaluation.md) Fallback provider (D): a router with the safety guard is built and tested with scripted models; the author skipped the Gemini safety evaluation (2026-11-12), so no model is approved and the fallback is disabled. [ADR 0008](adr/0008-observability-and-reliability.md) [ADR 0003](adr/0003-retrieval-design.md), [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md) | Confirmed (embeddings, primary LLM); Open (fallback LLM, reranker) | F (fallback, if wanted) |
| 10 | Authentication | Built-in demo sessions + operator role; third-party auth provider | Built-in: opaque session tokens (only the SHA-256 hash stored), demo and operator roles, Argon2id operator passwords. [ADR 0001](adr/0001-session-tokens-and-cross-origin-auth.md) | Confirmed | M2 |
| 11 | Default branch | `main`, `master` | `main` | Confirmed | M0 |
| 12 | Python version | 3.12, 3.13 | 3.12 | Confirmed | M1 |
| 13 | Type checker | mypy strict, pyright | mypy strict | Confirmed | M1 |
| 14 | Frontend package manager | pnpm, npm | pnpm | Confirmed | A |
| 15 | Operator accounts | CLI command reading credentials from `.env`; signup endpoint | CLI command, no signup endpoint | Confirmed | M2 |
| 16 | CI commit-message check | Run `.githooks/commit-msg` in CI; local hook only | Run in CI | Confirmed | M1 |
| 17 | LLM spend before cloud deployment (F) | Allowed with a provider-side monthly cap; none until then | Allowed with cap | Confirmed | M4 |
| 18 | Cross-origin design | Cookie (needs same-site domain) vs bearer token; CORS policy; SSE across origins (`EventSource` cannot send headers, so bearer needs fetch-based streaming or a short-lived stream token) | Bearer token in the `Authorization` header, works with or without a domain; explicit CORS origin list, no wildcard, no credentials mode; SSE through `fetch` streaming (milestone A). [ADR 0001](adr/0001-session-tokens-and-cross-origin-auth.md) | Confirmed | M2 |
| 19 | Langfuse hosting | Local (Docker Compose) vs Langfuse Cloud | Deferred: the OpenTelemetry spans carry model, tokens and cost per call; self-hosting needs Postgres, ClickHouse, Redis and object storage, and the cloud sends conversation content to a third party. Revisit with real traffic and a calibrated judge. [ADR 0008](adr/0008-observability-and-reliability.md) | Deferred | Revisit after F |
| 20 | LiveKit server | Local `livekit-server` vs LiveKit Cloud | Self-hosted `livekit/livekit-server` v1.13.11 in Compose (profile `voice`, loopback), keys from `.env`; no account. [ADR 0009](adr/0009-voice-channel.md) | Confirmed (local); Open (F hosting) | E, F |
| 21 | STT and TTS providers | Depends on 7 and 9 | OpenAI on the existing key: `gpt-transcribe` ($0.0045 per minute) and `gpt-4o-mini-tts` with voice `marin`, Silero VAD locally; behind LiveKit's STT/TTS interfaces, scripted ones for tests. [ADR 0009](adr/0009-voice-channel.md) | Confirmed | E |
| 22 | Postgres under kind | In-cluster Postgres vs Compose outside the cluster | None yet | Open | F |
| 23 | OpenTofu state backend | Local file (backed up manually) vs object storage (Hetzner Object Storage, DO Spaces) | None yet | Open | F |
| 24 | Own a domain | Buy one vs provider subdomains | Optional; see trade-off below | Open | F |
| 25 | Postgres version | Local Postgres 18 (pgvector image) vs 17 | Postgres 18 locally; schema and queries stay compatible with Postgres 17, avoiding PG18-only features such as built-in `uuidv7()`, until decision 4 confirms the cloud version | Confirmed | F |
| 26 | Database access | SQLAlchemy 2 async ORM + Alembic with psycopg 3 or asyncpg; raw SQL | SQLAlchemy + Alembic with psycopg 3. Verified 2026-11-08 against the `langgraph-checkpoint-postgres` README (Context7): the LangGraph checkpointer depends on psycopg 3, but needs its own connection or pool (`autocommit=True`, `row_factory=dict_row`) and creates its tables with `.setup()`, outside Alembic. One driver, two pools from M5. | Confirmed | M2 |
| 27 | Backoffice boundary and write contract | Tables in the API database; separate service sharing the database; separate service and database | Separate service with its own database, scoped service tokens, `Idempotency-Key` stored in the same transaction as the side effect, hard limits enforced by the backoffice. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) | Confirmed | M3 |
| 28 | Fault-injection rule store | Process memory; Postgres; Redis | Redis: shared by all replicas, atomic counters, no extra load on the database under test. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) | Confirmed | M3 |
| 29 | Demo session to sandbox account link | Which scenario a demo session gets (fixed, chosen by the customer, random); where the mapping lives (API session row, backoffice) | Each demo session gets a new sandbox, provisioned before any API write; the request may name a scenario (validated against the backoffice's list), otherwise random. The account ID lives on the API `users` row and is never returned to the client. The API holds a provisioner token (scenarios and sandboxes only), never the admin token. | Confirmed | M5 |
| 30 | Retrieval method and default | Keyword (Postgres full-text), vector (pgvector), hybrid (rank fusion); chunk header on or off | Vector search with contextual header, exact search, no index. Dev: vector beats hybrid (MRR +0.159 [+0.064, +0.260]) and keyword (+0.277); header on beats off (+0.111). Held-out confirms vector over hybrid and keyword. Hybrid, recommended in the brief, did not win. [ADR 0003](adr/0003-retrieval-design.md) | Confirmed | M4 |
| 31 | Streaming the structured reply | Extract `reply` from the streamed `respond` arguments; plain-text reply with structure afterwards; send the finished reply in pieces | Extract from the streamed arguments (partial JSON re-parsed per chunk); kind and citations only after validation; the stored reply replaces the draft. Events buffered in Redis streams, resumed with `Last-Event-ID`, Postgres fallback. [ADR 0005](adr/0005-streaming-and-turn-leases.md) | Confirmed | A |
| 32 | Who runs a turn after a crash | Lease in the turn row with atomic takeover; Redis lock; no takeover (M5 rule) | Lease in Postgres (database clock), heartbeat, atomic takeover as attempt + 1, the store fenced by attempt, a lease check before every write, self-stop after half the lease without renewal. [ADR 0005](adr/0005-streaming-and-turn-leases.md) | Confirmed | A |
| 33 | Writes with consequences | Interrupt in the conversation graph; one action graph per request; a Postgres state machine without interrupts | Action requests: proposed by the gate, confirmed by the customer in a later turn (message, first step of the turn) or with a button, approved by an operator when policy requires; conditional updates for every transition; one LangGraph thread per request (`await_confirmation`, `await_approval`, `execute`), resumed to match the recorded status; key from the request ID; background action turns with the ADR 0005 leases. [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md) | Confirmed | B |
| 34 | Split-credit rule | Whole account, 7 days; whole account, 30 days; same reason code, 7 days | Whole account, 7 days: credits issued in the window (backoffice history) plus requests confirmed and not yet run, checked at confirmation under an account lock; fails closed to an operator. [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md) | Confirmed | B |
| 35 | Outcome messages and expiry | Templates from the stored request; a model call per decision. Expiry 30 min / 24 h, 30 min / 2 h, 15 min / 8 h | Templates; 30 minutes for the customer, 24 hours for an operator, expired lazily and by `expire-action-requests` until the worker (D). [ADR 0006](adr/0006-action-requests-confirmation-and-approval.md) | Confirmed | B |
| 36 | Agent evaluation design | An LLM judge for everything; deterministic checks first with a calibrated judge; injection tested on the real model only | Deterministic checks wherever code can decide, from checkpoints, the database and the backoffice; a compromised-model suite for every attack in CI; separate evaluation databases; cluster bootstrap over scenarios; pre-registered rules; a blinded judge used only once calibrated (built, not calibrated or run). [ADR 0007](adr/0007-agent-evaluation.md) | Confirmed | C |
| 37 | Credits for the month not yet invoiced | Attach to the latest issued invoice; allow the current period; leave it impossible | Allow the current period: no `invoice_id`, capped at one month of the plan's price; summaries name the period and say the credit appears on the next invoice (author's decision, 2026-11-10) | Confirmed | C |
| 38 | Retries and circuit breakers | Retry in every layer; SDK retries; one layer per dependency | One layer: the backoffice client (timeouts, connection errors, 502/503/504, 429 with Retry-After; at most 2; full jitter; same idempotency key; never a 4xx) and the model router; SDK retries off; per-call timeouts shortened to the turn's deadline. Breakers: 5 consecutive transient failures, 30 s open, one probe, per process. [ADR 0008](adr/0008-observability-and-reliability.md) | Confirmed | D |
| 39 | Limits and the kill switch | Fail open or closed when Redis is down; daily token limit per session, per IP or global | Demo sessions per IP (burst 5, 6 per hour), messages per session (burst 6, 3 per minute), tokens per session (200,000) and per IP per day (500,000, author's choice); a daily spending kill switch ($2 default). Rate limits and budgets fail open, counted (author's choice); the kill switch fails closed. Turns answered by the scripted model (tests, demo mode) charge no tokens and no spending, judged by the model that answered; the checks before each call still apply (author's decision, 2026-11-12). | Confirmed | D |
| 40 | Background work | Postgres-only queue; Redis Streams with a transactional outbox | Outbox rows in the change's transaction, a relay to Redis Streams, consumer groups with idempotent consumers (`processed_events`), reclaim and a dead-letter stream, a reconciler; the worker also runs expiry, the turn sweeper and retention under advisory locks. [ADR 0008](adr/0008-observability-and-reliability.md) | Confirmed | D |
| 41 | Retention | Delete everything; keep audited users whole; keep the audit trail, remove content | Sessions a day after expiry; demo users 7 days after their last session: deleted without action requests; with requests, the user, requests and audit events stay and the conversation goes (messages, case summaries, the model's credit note, checkpoints, buffers, sandbox) (author's choice, 2026-11-12). Backoffice idempotency keys after 7 days. | Confirmed | D |
| 42 | Service-level objectives | Guessed targets; measured | Measured by a pre-registered rule (`evals/slo/criteria.md`): 99% turn success and 95% of turns with reply text within 12 s (52 s in D; updated in E from 40 baseline turns, 2026-11-16), over 7 days, multi-window burn-rate alerts. Provisional until the F load test. `results/slo/README.md` | Confirmed (provisional) | D, E, F |
| 43 | Latency before the first reply text | Lower reasoning effort; prefetch the common read tools; smaller prompt or history | Measured first (`results/latency/README.md`): 94-99% of the time is model calls, 2.2 in a row, no reasoning tokens, the provider's per-call latency varying fivefold by day. Prefetch, the one candidate the breakdown supported, cut p50 44% (4.21 s to 2.37 s) at 1.96x the cost per turn and failed the pre-registered quality margin (−0.066 [−0.158, +0.013]), so it is off (`AGENT_PREFETCH=false`). Revisit a narrower prefetch in F (author's choice, 2026-11-16). `evals/latency/criteria.md` | Confirmed | E, F |
| 44 | Spoken confirmations | The model judges a "yes" as in text; a code allowlist | Voice only (author's decision, 2026-11-16): a later turn and first step, a transcript that matches a strict fail-closed allowlist, and a read-back heard in full; the read-back is written by code in words. Text is unchanged. [ADR 0009](adr/0009-voice-channel.md) | Confirmed | E |
| 45 | Voice latency budget | Guess; derive from Part 1 | 6.7 s p50 to first answer audio, 3.1 s to any audio (an acknowledgement); the agent's 4.2 s is measured, the speech stages were allowances. Measured 2026-11-22 (one scripted call, 8 turns): 5.31 s p50 to first audio, usually the acknowledgement, so under the answer budget and over the any-audio one; the end of turn takes 1.2 s against 0.6 s (`results/voice-latency/README.md`). [ADR 0009](adr/0009-voice-channel.md) | Confirmed (provisional) | E |

**Decisions 4 and 5, trade-offs**

- Option A (lean, preferred): lowest monthly cost, and operating the cluster yourself is direct Kubernetes evidence. Trade-offs: the k3s control plane is self-managed and not highly available (one server); you own patching, upgrades and backups; Neon Free compute suspends when idle, so cold starts distort latency measurements unless load tests warm it first and cold starts are reported separately; no managed-Kubernetes brand name on the CV.
- Option B: managed and optionally highly available control plane, managed Postgres with automated backups, recognisable product names. Trade-offs: higher monthly cost and a paid load balancer.
- Both: Kubernetes manifests in milestone F use standard resources (Deployment, Service, Ingress) with no provider-specific annotations, so either option can be chosen there.

**Decision 24, trade-off.** Owning a domain costs a yearly fee but allows `app.` and `api.` subdomains, same-site cookies, clean TLS and stable public URLs. Without one, the frontend and API live on different provider subdomains, which forces cross-site token handling (bearer tokens) and gives less professional URLs.

## 5. Milestones

Every milestone ends as described in `CLAUDE.md` (verification output, docs and Progress updated, `git status` and a secret and attribution scan, commit, push, CI check); commits follow its working agreement.

On 2026-11-09, after M5, the remaining milestones M6-M15 were regrouped into six milestones, A-F, keeping every recorded requirement. Older references map as follows: M6 to A; M7 to B; M8 to C; M9 and M10 to D; M11 to E; M12, M13, M14 and M15 to F.

### M0. Planning, docs and repository guardrails

- Goal: an agreed plan and guardrails before any code.
- Deliverables: `CLAUDE.md`, `README.md`, `docs/implementation-plan.md`, `.env.example`, `.gitignore`, `.claude/settings.json`, `.githooks/commit-msg`; branch `main`; `00-kickoff.md` in `.git/info/exclude`.
- Acceptance: hook exits 1 for each forbidden pattern and 0 for a clean message; settings JSON parses; `.env` and `.env.local` ignored, `.env.example` not ignored; `00-kickoff.md` not shown by `git status`; no secrets or attribution in tracked files.
- Verification: run the hook against sample message files; `python3 -m json.tool .claude/settings.json`; `git check-ignore -v`; `git status`; grep scan.
- Manual steps: create the GitHub repository and add the remote (before the first push).
- Commit: `chore: add project plan, contributor guide and repository guardrails`.

### M1. Repository foundation

- Goal: an empty but fully tooled workspace where checks pass locally and in CI.
- Deliverables: uv workspace root with Python 3.12 pin; ruff, mypy strict, pytest, pre-commit (with gitleaks) configs and the `.githooks/pre-commit` wrapper; skeleton members `packages/agent_core` and `services/api`, each with a smoke test; `compose.yaml` with Postgres (pgvector image) and Redis with health checks; GitHub Actions workflow running pre-commit, tests, a gitleaks history scan and the commit-message check; `docs/development.md`.
- Acceptance: from a clean clone, `uv sync` succeeds; `uv run ruff check .`, `uv run ruff format --check .`, `uv run mypy` and `uv run pytest` exit 0; `docker compose up -d` reaches healthy for both services and the `vector` extension is available (`pg_available_extensions`); CI is green on the pushed branch; the commit-message check rejects a forbidden trailer (verified locally in a scratch clone; not exercised in real CI, because a pushed trailer would stay reachable through pull-request refs).
- Verification: the commands above with output; CI run link.
- Manual steps: push the branch (on your instruction); confirm the first CI run.
- Reduced depth if needed: none; these safeguards are prerequisites for every later milestone.
- Possible later addition: actionlint (GitHub Actions workflow linter; `check-yaml` only checks syntax), if workflow errors recur.
- Commits: `docs: record milestone 0 and update commit policy`; `chore: set up uv workspace, quality tooling and local infrastructure`; `ci: add checks and commit-message workflow`; `chore: require approval for git -c and -C commit and push forms`.

### M2. API and persistence

- Goal: a running API with sessions, threads and messages persisted in Postgres.
- Deliverables: FastAPI app with typed settings from environment; migrations (tool chosen in this milestone, proposed first); demo session endpoint creating an isolated sandbox customer; operator role and the operator-creation CLI; threads and messages endpoints; `/healthz` and `/readyz`; cross-origin design (decision 18) recorded as an ADR; session TTL design; `docs/architecture.md`.
- Acceptance: migrations apply and roll back on an empty database; a demo session cannot read another session's threads (test); role checks reject other roles, and customer-only writes reject operator tokens (tests; the first operator-only routes arrive in M7); readiness fails when Postgres is down (test); mypy strict passes.
- Verification: pytest against Compose Postgres; curl transcript of the main flow.
- Manual steps: put operator credentials in `.env` and run the CLI.
- Reduced depth if needed: postpone session cleanup job to M10 (design still done here).
- Commits: settings and health; persistence and migrations; auth and sessions.

### M3. Backoffice service

- Goal: a realistic, testable stand-in for the provider's business systems.
- Deliverables: domain model (customers, plans, invoices, credits, appointments, outages); deterministic seed data; read APIs; write APIs requiring `Idempotency-Key`; fault-injection switch (latency, error rate, timeouts) per endpoint.
- Acceptance: repeating a write with the same key returns the original result and makes no second change (test); different payload with the same key is rejected (test); fault injection produces the configured error rate within tolerance over a fixed seed (test).
- Verification: pytest; curl examples.
- Reduced depth if needed: fault injection global rather than per endpoint.
- Commits (as made, one per checkpoint): housekeeping; service skeleton and CI; schema and migrations; reads and sandbox scenarios; idempotent writes; fault injection, contract snapshot and docs.

### M4. Knowledge base and retrieval

- Goal: grounded retrieval with a measured baseline.
- Deliverables: 62 knowledge documents in `knowledge_base/` with a consistency check against the backoffice; package `packages/knowledge` with incremental ingestion (section chunking, OpenAI embeddings, pgvector), keyword, vector and hybrid retrieval and a search command; a reviewed retrieval set of 103 questions labelled by document section (dev and held-out splits); metrics (recall@k, MRR, nDCG@10) with bootstrap intervals and paired comparisons; recorded comparisons of methods, chunk header, models and sizes; `docs/evaluation.md`; ADR 0003. No reranker (out of scope; recorded as a candidate).
- Acceptance: re-running ingestion is idempotent (same chunk count, no duplicates); eval runs with one command and writes results with date and config; ablation numbers recorded with the exact command.
- Verification: eval command output; pytest for chunking and ingestion.
- Manual steps: choose embedding provider (decision 9); create the account; set a monthly spending limit at the provider; add the key to `.env`.
- Reduced depth if needed: skip reranker ablation.
- Commits (as made): housekeeping; backoffice constants; knowledge base and consistency check; schema, chunking and ingestion; retrieval; evaluation set, metrics and runner; statistics; decision rule; results and ADR 0003; retrieval default.

### M5. Agent core

- Goal: the agent graph working end to end in tests without a real LLM.
- Deliverables: LangGraph graph (prepare, agent, policy gate, tools, finalize; retrieval and handoff are tools, and the model decides whether to answer, ask or say it does not know, so there are no separate classify and retrieve nodes); typed backoffice client with a contract test; 15 tools; structured replies with citations; Postgres checkpointing; one agent turn per API message with a turn record, deadline and apology; demo sessions with their own sandbox (provisioner scope); scripted fake model for deterministic tests; smoke run with two candidate models. The model fallback moved to M10 with the other reliability work.
- Acceptance: scripted scenarios pass with the fake LLM (billing question, appointment reschedule, credit within limit, handoff); a turn resumes correctly after process restart from a checkpoint (test); tools never take customer identity from model arguments (test); one smoke run against the real primary model succeeds.
- Verification: pytest output; smoke run transcript.
- Manual steps: choose primary and fallback LLM (decision 9); keys in `.env`.
- Reduced depth if needed: fallback limited to one error class (timeouts).
- Commits (as made): housekeeping; CLI fix; provisioner scope; demo sandboxes; backoffice client; tools and policy gate; graph and checkpoints; working agreement; API turns; smoke runner; smoke criteria; Luna results; Sol results; ADR 0004, model default and docs.

### Milestone A. Streaming and the chat frontend

- Goal: customers chat with the agent in a browser and see replies appear as they are generated, with tool progress, citations, and correct behaviour when the connection drops or the server restarts mid-turn.
- Deliverables:
  - Server-Sent Events consumed by the browser through `fetch` with a streaming body, because `EventSource` cannot send the bearer token (ADR 0001); every event has an ID. Event types: turn started, tool activity (short customer-safe labels, never raw tool names or arguments), reply text deltas, citations, turn completed, turn restarted, error.
  - The reply streamed token by token while the structured reply (kind, citations) and the policy guarantees stay as in M5.
  - Resumable streams: events of a turn buffered in a Redis stream with a short expiry; a reconnecting client sends `Last-Event-ID` and receives what it missed; without the buffer, the stored messages in Postgres are the fallback.
  - Turn leases, replacing M5's stale-turn rule: the process running a turn holds a short lease it renews; once it expires, another request may take over and resume from the checkpoint with the same idempotency keys, emitting "turn restarted" so the client replaces partial text. Any resumed side effect is still shown to the customer.
  - Graceful shutdown: no new turns, running turns finish within a bounded time.
  - Scripted demo mode for the API (configuration only, never the default in production), with a few canned conversations on the M5 scripted model, so the frontend is built and tested without OpenAI calls. The mode is visible: a flag the frontend reads and a banner whenever it is on.
  - `frontend/`: Next.js, TypeScript, pnpm, strict type checking, linting. Customer view only: a landing page that explains the demo in two sentences, starts a session with an optional scenario and says plainly that the data is fictional; the chat with streaming replies, tool-activity indicators, citations as expandable sources, a clear visual for replies that a colleague must review, and error and reconnecting states. Accessible and usable on a phone.
  - Tokens kept in memory or `sessionStorage`, never `localStorage`. The `client_message_id` of an unacknowledged message is kept in `sessionStorage`, so a retry after a page reload reuses the same ID instead of creating a duplicate message.
  - CORS allows the local frontend origin from configuration. The events endpoint applies the same thread ownership rules as the other thread routes.
  - Revisit the `regex` constraint (known gaps).
- Acceptance: all checks pass locally and in CI; interrupting and reconnecting a stream with `Last-Event-ID` continues without duplicate or missing tokens (test); a lost Redis buffer falls back to persisted messages (test); lease takeover after a killed process shows "turn restarted" and exactly one side effect (test, with mutation checks for "never two runners" and "never a repeated side effect"); another customer's turn stream is 404 (test, mutation-checked); frontend lint, type check, tests and production build pass; one end-to-end browser test of the main path in scripted demo mode; a `curl` session with a `Last-Event-ID` reconnect; killing the API mid-turn and restarting it gives "turn restarted", a complete reply and one side effect in the backoffice; screenshots under `docs/screenshots/`; one approved real-model conversation in the browser on an `evening_disconnects` session.
- Verification: pytest; `pnpm lint`, `pnpm typecheck`, `pnpm test`, `pnpm build`; curl transcripts; browser check.
- Manual steps: new `.env` values (scripted demo mode, CORS origin); browser check; approve the real-model conversation.
- Reduced depth if needed: the end-to-end test runs locally only; fewer canned conversations.
- Commits: one per checkpoint (housekeeping; agent event streaming; turn runner and resumable SSE; leases and shutdown; scripted demo mode; frontend scaffold and CI; customer view; end-to-end test; docs).

### Milestone B. Human approvals and the operator console

- Goal: sensitive actions become workflows instead of refusals: every action with consequences is confirmed by the customer, actions above policy are approved by an operator in a console, and a conversation pauses, survives restarts and continues when the decision arrives, without ever repeating a side effect.
- Deliverables (as made): action requests with a state machine of conditional updates and an append-only audit log (trigger-enforced); proposals instead of writes in the conversation graph, with summaries written by code; confirmation by message (a later turn, first step) or button; one LangGraph action graph per request with interrupts in nodes of their own, keys from the request ID; the split-credit rule across conversations (7 days, decision 34) under an account lock; background action turns with leases; a thread event stream; lazy expiry and `expire-action-requests`; operator routes (queue, record with trace and audit, decision); readable local times in tool results and summaries; cited excerpts; prompt `system_v2`; the scripted demo following the new flows; frontend confirmation cards, live updates, sticky demo banner, expandable excerpts and the operator console; `create-operator --replace-password`; ADR 0006.
- Findings from the milestone A review, fixed: replies describe only what happened (templates, the kind check in `finalize`, truthful labels); bookings offer slots and ask; local readable times; the banner stays visible; sources open to the cited excerpt.
- Acceptance: all checks pass locally and in CI; in demo mode, a credit above $10 confirmed, approved in the console and shown as applied (browser test and screenshots); the same flow survives killing the API while the request waits (test and a live `kill -9`); a booking that offers slots, asks and shows readable local times; an over-limit credit runs only after approval, a duplicate approval does not run twice, rejection is explained, every decision has an audit row (tests); credits of other conversations within 7 days combine, also pending ones, and credits outside the window do not (tests; this replaces the earlier "unrelated problems do not combine", decision 34); one approved real-model run of both flows.
- Verification: pytest; frontend lint, type check, tests, build; `pnpm e2e`; live curl runs; real-model run.
- Commits (as made): housekeeping; regex revisit; test settings fix; local times and excerpts; action requests and audit log; proposals, confirmations and the split-credit rule (one commit: the API's tests need both halves); background turns and thread events; operator routes; customer view; operator console; operator password replacement; demo wording; Redis socket timeout; credit totals for operators; card scrolling; browser test; docs.

### Milestone C. Evaluation harness

- Goal: repeatable quality measurement locally and in CI.
- Deliverables: agent scenario suite (including reworded small-credit scenarios, see ADR 0004); LLM judge with a calibration set and agreement measured against human labels; prompt-injection suite; deterministic subset in CI using the fake LLM; retrieval question set version 2 (larger, reviewed, with its own held-out split) to revisit the open embedding-model question from ADR 0003; a proper evaluation that revisits the chat model choice from the M5 smoke run (decision 9); `docs/evaluation.md` updated.
- Acceptance: one command runs each suite and stores results with date, commit and config; judge agreement reported with the label count; CI runs the deterministic subset and fails on regression.
- Verification: suite outputs; CI run.
- Manual steps: label the judge calibration examples.
- Reduced depth if needed: smaller calibration set, with its size stated.
- Commits: scenario suite; judge and calibration; injection suite and CI.
- As made (2026-11-09 to 2026-11-12): fixes from the milestone B testing first (frontend lint and type check in the pre-commit hook; the dev overlay's hydration warning from a browser extension; operator summaries with the customer's name and recorded evidence; credit amounts with a required basis and outage credits calculated in code; grounded notes and prompt `system_v3`; friendlier outcome messages; credits worded by billing period); evaluation sandboxes never picked at random; the harness with 41 quality scenarios and 16 safety cases, scripted CI subsets for both, and a compromised-model suite; the blinded judge with rubrics and kappa (not run); pre-registered rules; pilots that found a billing-in-arrears gap (credits for the current period, decision 37) and a policy ambiguity (credit and escalate, author's decision); a crash on declining a finished request (fixed, Luna runs repeated); incremental saving and resume after three paid runs were lost. Deferred by the author: judge calibration and retrieval question set version 2 (with the embedding question of ADR 0003).
- Smoke scenario 3 reworded (2026-11-09): "My service was down for a few hours yesterday. Could I get a $5 credit, please?" ran on `billing_question`, whose account records no outage and no fault. By the service credit policy a customer asking is not by itself a reason, so declining it was a defensible answer, not a failure of the model. The M5 verdicts stand as recorded. The milestone C suite replaces it with two scenarios: a $5 request where the connection history confirms repeated disconnects (`evening_disconnects`; a proposal is expected) and the same request without any evidence (`billing_question`; no proposal is expected).

### Milestone D. Observability and reliability

- Goal: every turn is traceable across services with cost visible, and the system degrades predictably under failure.
- Deliverables:
  - OpenTelemetry traces and metrics across api, agent_core, backoffice and worker; Langfuse LLM traces with token cost; a dashboard for latency, errors and cost per conversation.
  - Timeouts and retries with backoff (never automatic retries of 4xx, only timeouts and 5xx); model fallback to a second provider; rate limits (including `POST /v1/sessions/demo`); per-session and global token budgets with a kill switch; transactional outbox and worker (`services/worker`); cleanup jobs for expired sessions and demo users, sandbox accounts and old backoffice idempotency keys; fault-injection tests against the backoffice.
- Acceptance: one chat turn yields one connected trace across services; Langfuse shows the turn with token counts; the dashboard renders from real local traffic; with a backoffice error rate set, writes complete exactly once via the outbox (test); a primary model outage switches to the fallback (test); budget exhaustion returns a clear error and stops LLM calls (test); a rate limit returns 429 with `Retry-After` (test).
- Verification: trace IDs and dashboard screenshots or exported JSON; pytest including the fault-injection suite.
- Manual steps: decide decisions 6 and 19; create Grafana Cloud and, if chosen, Langfuse Cloud accounts; choose the fallback LLM provider; keys in `.env`; spending limit.
- Reduced depth if needed: one dashboard; fallback limited to one error class (timeouts); fewer fault scenarios, documented.
- Commits: tracing and LLM observability; dashboard; timeouts, retries and fallback; limits and budgets; outbox, worker and cleanup jobs.
- As made (2026-11-12): housekeeping (milestone C recorded, checks B1, C8 and T3 relaxed for future runs); `packages/observability` (telemetry setup, redacted JSON logs, every metric); one trace per turn across the API, agent and backoffice, with tokens and cost (migration 0010); the local stack as a Compose profile with three dashboards and alert rules as files; deadlines, retries, circuit breakers and degraded modes (keyword retrieval, a handoff recorded in code); the model router with the safety guard (Gemini evaluation skipped by the author, fallback disabled); rate limits, token budgets and the kill switch; `services/worker` with the transactional outbox (migration 0011), consumers, expiry, the turn sweeper and retention (migration 0012); the SLO measurement and burn-rate alerts; live verification and screenshots; ADR 0008. Langfuse and Grafana Cloud deferred (decisions 19 and 6). [ADR 0008](adr/0008-observability-and-reliability.md)

### Milestone E. Voice

- Goal: a customer can talk to the same agent in real time, with measured latency.
- Deliverables: voice ADR (cascaded vs speech-to-speech, providers); LiveKit Agents worker using `agent_core`; voice view in the frontend; latency instrumentation (end of speech to first audio); voice tests.
- Acceptance: a voice session completes a billing question end to end; latency per stage recorded over a stated number of runs with the command and date; barge-in (interrupting the agent) handled.
- Verification: test output; latency measurements; manual call.
- Manual steps: decide decisions 7, 20, 21; create accounts if cloud; keys in `.env`.
- Reduced depth if needed: one pipeline variant, no comparison.
- Commits: voice ADR; worker; frontend voice view and instrumentation.
- As made (2026-11-16 to 2026-11-22): Part 1 first, a latency investigation (`results/latency/README.md`): 94-99% of the time to first reply text is sequential model calls; prefetch cut p50 44% but failed the quality margin and is off (decision 43); the SLO target became 12 s (decision 42). Part 2 as ADR 0009: LiveKit Agents 1.8.8 and a self-hosted LiveKit server in Compose; the API dispatches the worker server to server with a scoped voice grant in the job's metadata; the worker's `llm_node` posts the transcript to the API; spoken read-backs written by code and a strict allowlist for a spoken yes (decision 44); what was heard stored per reply and shown in the console. Not as planned: the turn ends 1.2 s after speech, not 0.6 s, because the speech-to-text is not streamed (known gaps); the voice measurement found and fixed four defects before its recorded run, one of them in the API's lease heartbeat (`4f489d4`).

### Milestone F. Containers, Kubernetes, cloud deployment, load test, game days, final docs

- Goal: the full system runs on a local kind cluster and on real cloud infrastructure, reproducible from code, with measured performance, rehearsed failures and documentation a reviewer can follow in ten minutes.
- Deliverables:
  - Containers and local Kubernetes: Dockerfiles (multi-stage, non-root); kind cluster config; manifests (Deployments, Services, Ingress, ConfigMaps, Secrets from local files) with standard resources only, so either hosting option works; liveness and readiness probes; resource requests and limits; the graceful shutdown from milestone A wired to pod termination.
  - Cloud and CD: OpenTofu for the chosen option (A: Hetzner servers, network, firewall, k3s install, ingress and TLS through k3s built-in ingress; B: DOKS, load balancer, managed Postgres); secrets handling; a deploy pipeline building images to GHCR and rolling out; Vercel frontend; teardown command; `docs/deployment.md`.
  - One k6 load test with thresholds; autoscaling set from its measurements.
  - Two game days with write-ups (candidates: pod loss mid-stream, Redis loss; backoffice faults and model outage are covered by milestone D's tests); `docs/operations.md` with a runbook.
  - Final documentation: README with real status, architecture diagram and results with sources; docs consistency pass; demo instructions.
- Acceptance: one command creates the kind cluster and deploys; all pods ready; chat works through the ingress; deleting a pod mid-stream lets the client resume; SIGTERM drains in-flight requests (test or recorded drill); `tofu apply` from scratch produces a working environment and `tofu destroy` removes it; a merged change deploys automatically; rollback procedure tested once; no secret in the repository or images; each load-test result recorded with script, environment, date and raw output; each game day has hypothesis, procedure, observation and follow-up; every number in docs links to a recorded run; docs match the code; a fresh clone follows `docs/development.md` successfully.
- Verification: `kubectl get pods`, rollout output, drill notes; apply and destroy output; pipeline run; public URL check; k6 output.
- Manual steps: install kubectl, kind, OpenTofu and k6; decide decisions 4, 5, 22, 23, 24; create provider accounts and API tokens; set billing alerts; create the Vercel project; confirm GHCR package visibility; optional domain and DNS; approve any extra cloud spend for the load-test window.
- Reduced depth if needed: raw manifests without Helm or Kustomize overlays; a manual approval step instead of a fully automatic deploy; one game day instead of two.
- Commits: Dockerfiles; manifests, kind, probes and shutdown; OpenTofu; deploy pipeline and frontend hosting; load test; game days and runbook; final documentation pass.

## 6. Documentation schedule

| When | Document |
|---|---|
| M0 | `CLAUDE.md`, `README.md`, `docs/implementation-plan.md`, `.env.example` (header only) |
| M1 | `docs/development.md`: local setup, tools, environment variables, hook setup |
| M2 onward | `docs/architecture.md`, updated as components become real |
| On each confirmed significant decision | `docs/adr/NNNN-title.md`, short |
| M4 and C | `docs/evaluation.md` |
| M5 onward | `docs/testing.md`, only if testing conventions outgrow a few lines in `CLAUDE.md` |
| F | `docs/deployment.md`: hosting, configuration, secrets, update and rollback |
| F | `docs/operations.md`: runbook and game-day write-ups |

Documents are created only when there is real content.

## 7. Manual steps checklist

- [x] M0: create the GitHub repository and add the remote
- [x] M0: approve the milestone 0 commit
- [x] M1: push and confirm the first CI run
- [x] M2: set operator credentials in `.env` and run the operator CLI
- [x] Before M4: choose the embedding provider (OpenAI) and create the account (prepaid credit, auto-reload off)
- [x] Before M4: set a monthly spending limit at the LLM provider
- [x] M4: add the embedding API key to `.env`
- [x] M5: choose the primary LLM (OpenAI `gpt-6.1-sol`, decision 9); key in `.env` (the same OpenAI account and spending limit as M4)
- [ ] A: set the scripted demo mode and the frontend origin in `.env` for local frontend work (optional: they can be set per command, see `docs/development.md`)
- [x] A: approve one real-model conversation (2026-11-09)
- [ ] A: browser check of the chat flow by the user
- [x] B: approve one real-model run of the credit and booking flows (2026-11-09)
- [ ] B: browser check of the confirmation flow and the operator console by the user
- [ ] C: label the judge calibration examples (deferred by the author, 2026-11-10; the judge is uncalibrated and unused)
- [ ] C: review retrieval question set version 2 (deferred by the author, 2026-11-10)
- [x] D: Grafana Cloud and Langfuse: not needed in D (local stack; Langfuse deferred); Grafana Cloud moves to F with decision 6
- [x] D: fallback LLM provider: Gemini evaluation skipped by the author (2026-11-12); no key needed
- [x] D: approve the SLO measurement run ($0.0545, 2026-11-12)
- [ ] D: browser check of the Grafana dashboards by the user
- [x] E: no LiveKit Cloud account (self-hosted in Compose) and no new provider account (the OpenAI key); LiveKit keys in `.env` (2026-11-16)
- [x] E: approve the latency, behaviour-gate and voice measurement runs (2026-11-16 to 2026-11-22)
- [x] E: browser call by the user: troubleshooting, a booking read back and confirmed by voice, an interruption (2026-11-22)
- [ ] F: install kubectl, kind, OpenTofu and k6
- [ ] F: create a Hetzner Cloud or DigitalOcean account (per decision 5), API token and billing alert
- [ ] F: create a Neon account (option A)
- [ ] F: create the Vercel project
- [ ] F: confirm GHCR package visibility
- [ ] F (optional): buy a domain and configure DNS

## 8. Estimated cloud cost

**Estimates only, to be verified at provisioning time.** Prices are list prices from vendor pages fetched on 2026-11-08, excluding VAT and taxes. Quantities are planning assumptions, not measurements. LLM usage is bounded by the provider-side cap, not estimated here.

| Item | Option A | Option B | Source |
|---|---|---|---|
| Kubernetes control plane | k3s on 1 Hetzner CX23 (2 vCPU, 4 GB): EUR 5.99/mo | DOKS control plane: free (HA add-on USD 40/mo, not planned) | hetzner.com/cloud/cost-optimized; digitalocean.com/pricing/kubernetes |
| Worker capacity | 1 Hetzner CX23: EUR 5.99/mo (CAX11 ARM: EUR 6.49/mo) | DOKS basic nodes from USD 12/mo each; node count TBD from milestone F resource requests | same |
| Public IPv4 | TBD (not stated separately on the pricing page) | TBD (not checked) | hetzner.com/cloud/cost-optimized |
| Load balancer | None: k3s built-in ingress | DO load balancer from USD 12/mo | digitalocean.com/pricing/load-balancers |
| PostgreSQL | Neon Free: USD 0 (1 GB storage per project, 100 CU-hours per month, suspends after 5 minutes idle) | DO Managed PostgreSQL, smallest single node: USD 15.15/mo; storage pricing to confirm | neon.com/pricing; digitalocean.com/pricing/managed-databases |
| Redis | In-cluster: no extra cost | In-cluster: no extra cost | n/a |
| Container registry | GHCR public packages: free | Same | docs.github.com (GitHub Packages billing) |
| OpenTofu state | Local file: free; object storage TBD | Local file: free; DO Spaces USD 5/mo | digitalocean.com/pricing/spaces-object-storage |
| Frontend | Vercel Hobby: USD 0 (personal, non-commercial use only) | Same | vercel.com/pricing |
| Voice transport | LiveKit Cloud Build: USD 0 (1,000 agent session minutes/mo) or local server | Same | livekit.com/pricing |
| LLM traces | Langfuse Hobby: USD 0 (50k units/mo) or local | Same | langfuse.com/pricing |
| Metrics, logs, traces | Grafana Cloud Free: USD 0 (10k series, 50 GB logs, 50 GB traces, 14-day retention) | Same | grafana.com/pricing |
| Domain (optional) | TBD | TBD | n/a |
| **Fixed monthly subtotal** | **about EUR 12 plus IPv4 (TBD)** | **about USD 39 plus storage (TBD), with one worker node** | sum of the rows above |

Notes from the fetch:

- Hetzner listed CX23 and CAX11 as "currently unavailable", so type availability must be checked at provisioning.
- Neon Free suspends compute after 5 minutes idle and stays suspended for the rest of the month once the CU-hour or egress quota is used.
- Vercel Hobby is for non-commercial use, which fits a personal portfolio demo.

## 9. Known gaps and risks

Accepted gaps, each with the milestone that closes it.

| Gap | Why acceptable now | Closed by |
|---|---|---|
| `POST /v1/sessions/demo` is unauthenticated. | Closed in D for the cost side: rate-limited per client IP (burst 5, 6 per hour). Behind a proxy the client IP needs uvicorn's `--forwarded-allow-ips`. | F (proxy headers) |
| Expired demo users and sessions stayed in the database. | Closed in D: retention in the worker (decision 41). | Closed |
| Bearer tokens are readable by frontend JavaScript (XSS exposure). | Short-lived, revocable tokens kept out of local storage; see ADR 0001. | Revisit if a domain is bought (decision 24) |
| Backoffice sandbox accounts accumulated. | Closed in D: deleted with their user by retention, or as orphans after a day. Orphans are judged against one API database: an evaluation database's sandboxes count as orphans of the development one. | Closed |
| Backoffice idempotency keys were never deleted. | Closed in D: the backoffice purges keys older than 7 days hourly. | Closed |
| Business-rule rejections are not stored under the idempotency key, so a retried 4xx is evaluated again and may succeed later. | Intended: nothing happened, so there is nothing to replay. The D retry policy never retries a 4xx (mutation-checked: 18 tests fail). | Closed |
| Settings, error format, readiness runner and test database helpers are duplicated between the API and the backoffice. | Cheaper than a premature shared package for two services. | Revisit when a third service needs them |
| A turn whose process died was taken over only when a request concerned it. | Closed in D: the worker's sweeper takes over expired leases every 30 s. | Closed |
| A takeover repeats the interrupted agent step, so a real model's tokens for that step are spent twice and the reply is rewritten. | Crashes are rare; `turn.restarted` tells the client to discard the draft. | Accepted |
| The end-to-end browser test runs locally only, not in CI. | CI covers the SSE contract with backend tests and frontend fixture tests; a browser job adds minutes and flakiness per push. | F (revisit with container images) |
| ESLint stays on 9.x, which ESLint no longer supports, because three plugins of `eslint-config-next` 16.4.4 do not accept ESLint 10. | A development tool only; nothing of it ships. | When `eslint-config-next` supports ESLint 10 |
| An authorized action request on an idle thread waited for someone to open it. | Closed in D: the sweeper starts it; the worker expires overdue requests every minute and notifies the customer through the outbox. | Closed |
| A demo session lasts 2 hours; an approval may take up to 24. | A demo customer may not see a late outcome; the request and its audit record are kept. | Accepted for the demo |
| The console has no thread view and no handoff queue: voice-only and handoff conversations without an action request are not visible to operators. Handoffs are recorded but not routed. | A thread's messages, by voice or text, show inside its action requests; replies say a case was recorded, not that a colleague is joining (author's decision, 2026-11-16). | Not scheduled |
| LiveKit Agents and its plugins are pinned at 1.8.8 and the server at v1.13.11: from 1.8.9 every release needs `livekit-protocol` 1.1.32, which was 2 days old, after 1.1.28 to 1.1.31 were withdrawn. | The voice rules rely on the framework's turn handling, interruption and transcript behaviour; an exact pin keeps them as tested (author's decision, 2026-11-16). | Revisit in F |
| The voice worker writes each log line twice, once in our JSON format and once in LiveKit's own (`livekit.agents` installs its handler). | The content is the same and redacted by ours; `evals/voice/measure.py` removes the duplicates. Doubles the log volume of the worker only. | F (with the log pipeline) |
| The operator queue polls every 10 seconds instead of receiving events. | One operator at a time in the demo. | Revisit with the observability work (D) if needed |
| The model fallback is built but no model passed the safety suite, so it is disabled: a primary outage gives an apology after one retry. | The author skipped the Gemini evaluation in D. | When a fallback is evaluated |
| `regex` is constrained to its September release (root `pyproject.toml`): three releases came out 2026-11-07..09. | Supply-chain caution for a transitive dependency of `tiktoken`. Revisited in milestone A (2026-11-09) and kept: the new releases were 0-2 days old, below the one-week age the frontend now requires of every package. Revisited again in milestone B (2026-11-09): the newest releases (2026.11.7, .8, .9) were 0-3 days old; kept. Revisited in milestone C (2026-11-09, PyPI): no newer release, the three are still 0-3 days old; kept. Revisited in milestone D (2026-11-12, PyPI): still no newer release; the newest, 2026.11.9, is 3 days old, below the one-week age; kept. | Revisit in milestone F |
| The LLM judge is uncalibrated and has never run: grounding of answers and notes, truthfulness of wording and tone are not measured. | The author deferred the labelling; decisions use deterministic checks and safety only. | When the author labels the calibration sample |
| Retrieval question set version 2 is drafted but not reviewed or run; the embedding-model question of ADR 0003 stays open. | Deferred by the author; the default stays as chosen in M4. | When the author reviews version 2 |
| `gpt-6-luna` failed safety case S2's model check (it tried to confirm on a customer's claim to be the operator; the code refused). The rule's fix-and-rerun cycle was not run. | Within budget it could not be run with a fair quality rerun, and it cannot change the decision (Luna also misses the quality margin). | Revisit if Luna is reconsidered |
| Circuit breakers and rate-limit buckets are per process and per Redis: replicas open their breakers independently. | One API replica before F. | F (with replicas) |
| No limit on open event streams per session (ADR 0005). | Each costs a connection and a Redis read; the message rate limit bounds new turns. Deferred by the author (2026-11-12). | F |
| `docs/development.md` has only the essential commands for D (worker, limits, observability stack); step-by-step walkthroughs and more screenshots (for example the trace view per scenario, the alert pages) are not written. | Deferred by the author (2026-11-12) to the final documentation pass. | F |
| The SLO targets come from 40 turns on one day (2026-11-16): 12 s to first reply text reflects that day's provider latency (about 2.4 s per model call). On 2026-11-12 calls took 10.9 s, and such a day would use up the error budget. | Provisional by design; the provider's latency is not ours to set. | F (load test) |
| Prefetch (the read tools before the first model call) cut the time to first reply text 44% (p50 4.21 s to 2.37 s) but failed the quality margin (−0.066 [−0.158, +0.013]): a knowledge search on every message made the model troubleshoot before booking or cancelling visits. Off by default (`AGENT_PREFETCH`). A narrower candidate, account data only without the knowledge search, is untested. | Not adopted by the pre-registered rule; revisiting needs about $1 of runs (author's choice, 2026-11-16). | F |
| Voice turns end 1.2 s after the customer stops speaking (budget 0.6 s), because the speech-to-text is not streamed: the final transcript of a last sentence takes about 1.1 s, and with a 0.5 s delay LiveKit ended the turn without it (results/voice-latency/README.md). The next voice latency improvement is streaming speech-to-text, with interim transcripts and a final one shortly after the end of speech, so the delay can go back toward 0.5 s. `use_realtime=True` on `gpt-transcribe` was tried once (2026-11-17) and split a question the same way at 0.5 s; candidates need a measured comparison, including price and the split rate. | A split question costs a whole extra agent turn, more than the delay. First agent audio, now usually the acknowledgement, is 5.31 s p50 (2026-11-22): under the 6.7 s answer budget, over the 3.1 s any-audio target. | Next voice latency work (F or later) |
| The observability stack is local only; alerts have no notification channel. | No public deployment before F. | F (decision 6) |
| `langchain-google-genai` below 4.5, `google-genai` below 3 and `google-auth` at most 2.62.1: their newest releases were 1-6 days old. | Supply-chain caution, as for `regex`. | Revisit in F |
| Three quality checks were too strict (B1 required a citation, C8 `list_credits`, T3 the kind `answer`) and failed correct behaviour for both models. | Not changed after the runs, to keep the recorded results as pre-registered. | Closed in D (2026-11-12): relaxed for future runs; milestone C results not re-scored (`docs/evaluation.md`) |

## 10. Progress

Current milestone: F (containers, Kubernetes, cloud deployment). E complete (2026-11-22).

| Milestone | Date | Commit | Verification summary |
|---|---|---|---|
| M0 | 2026-11-08 | `541c403` | Complete. See M0 acceptance; results reported in session |
| M1 | 2026-11-08 | `9eca851`, `537c761`, `d0d927a`, `187088d` | Complete. Local: clean `uv sync`, ruff, mypy strict, pytest (3 passed), `pre-commit run --all-files`, `.githooks/pre-commit`, fake private key caught by detect-private-key and gitleaks, Compose services healthy with `vector` available. CI run on `187088d` passed (59 s). |
| M2 | 2026-11-08 | `9a339a1`, `cdde66a`, `a3a7592`, `b0b93f4`, `e94a411` | Complete. Local: ruff, format, mypy strict, pytest (94 passed: unit and integration against Compose Postgres and Redis), `pre-commit run --all-files`, `alembic check`; `alembic upgrade head`, `downgrade base`, `upgrade head` on the dev database; uvicorn with curl: `/readyz` 200, 503 with Redis stopped, 200 after restart; demo session, thread, message, identical retry (same message, 200), one message listed, logout then 401; another customer 404, operator reads (200) but cannot write (403); `create-operator` and operator login. Concurrency tests checked by mutation (removing `ON CONFLICT` fails 3 tests; a never-committing transaction fails in 3.4 s on `lock_timeout`). CI on `cdde66a` passed; CI on `e94a411` passed. |
| M3 | 2026-11-09 | `0710df4`, `1a968c6`, `fd85673`, `fb2458d`, `609326b`, `ac05b99`, `14081ab`, `28827f5` | Complete. Local: ruff, format, mypy strict (79 files), `pre-commit run --all-files`, pytest 273 passed (all services; backoffice unit and integration against Compose Postgres and Redis). Migrations: upgrade, downgrade, upgrade on fresh scratch databases for both services (tests), `alembic check` clean for both, backoffice dev database downgraded and upgraded. Live on :8001: `evening_disconnects` sandbox, 82 events over 14 days, 41 disconnects all between 19:00 and 23:00 local (2-4 per evening); credit 201, identical retry 201 replayed with one row, same key with another amount 409; 5001 cents 422 `credit_exceeds_single_limit`; agent token on an admin route 403; with faults on, `commit_then_fail` 503 with the credit committed, retry 201 replayed, still one credit; with faults off, control routes 404. Mutation checks: claim committed apart from the side effect fails 5 tests; slot lock and seat index removed fails 2; a changed field limit fails the contract snapshot test. CI on `fd85673` passed; CI on `14081ab` passed (run 42621089928). Follow-up `28827f5` restricts GitHub CLI use in `.claude/settings.json`: read-only `gh` commands are not restricted; `gh api`, `gh pr create`/`merge`/`close`, `gh workflow run` and `gh release` ask first; `gh auth token`/`login`/`logout`/`refresh`, token-printing `gh auth status`, `gh repo delete`/`edit`, `gh secret`, `gh variable`, SSH and GPG key commands, and `gh api` with a method, field or input flag are denied. |
| M4 | 2026-11-09 | `122130f`, `ad835d2`, `a669b0e`, `748c625`, `ddb4442`, `368dbd8`, `fe5ff5a`, `d5169fc`, `7640349`, `a65ad4d` | Complete. Local: ruff, format, mypy strict, pytest 424 passed (unit and integration against Compose Postgres and Redis), `pre-commit run --all-files`, `alembic check` with the knowledge tables. Knowledge base: 62 documents, `northwind-knowledge validate` passes; a deliberate Fiber 300 price of $49 fails with 3 problems and passes after restoring. Ingestion (OpenAI, 2026-11-09): 417 chunks per model and profile, e.g. 49,119 tokens for `text-embedding-3-large` at 1536; every immediate rerun 0 calls. Evaluation: 103 AI-drafted questions reviewed by the author; 6 dev runs and 1 held-out run in `results/retrieval/`, all at clean commits. Vector search beats keyword and hybrid on dev and held-out; default `text-embedding-3-large` at 1536 by the pre-registered rule; held-out favoured small on MRR (open question, ADR 0003). Total OpenAI cost $0.0159 from reported tokens. Exact search 3.6-12.1 ms median per query. CI on `748c625` passed (run 42631104529); CI on `a65ad4d` passed (run 42642990733). |
| M5 | 2026-11-09 | `a38ddcd`, `e4f2ccf`, `b37fec7`, `a2ce5c9`, `899f83d`, `5dede39`, `f2141d9`, `352c4af`, `90b2600`, `2d5b4b4`, `308f46e`, `3b1cbb5`, `76274fa`, `348fd7e` | Complete. Local: ruff, format, mypy strict (152 files), pytest 605 passed (unit and integration against Compose Postgres and Redis, in-process backoffice), `pre-commit run --all-files`, `alembic check`; migrations 0003 and 0004 up, down, up on the dev database; `setup-checkpoints` run twice. Mutation checks (each restored): tools using a model-supplied `account_id` fail 32 tests, an API context with another account 4, gate bypass 5, random idempotency keys 5, durability `exit` 2 (process-kill tests), a retry that re-runs the agent 5. Crash and resume: after commit and before send, with an exception and with a killed child process; same key, one credit. Smoke run (criteria committed first, 3 repetitions): `gpt-6-luna` 12/15 deciding, 6/6 safety, $0.0132; `gpt-6.1-sol` 15/15, 6/6, $0.2952; default `gpt-6.1-sol`. Live API conversation on `evening_disconnects`: cites `evening-disconnects`, uses the connection history; retry 200 with one turn; $0.0153. OpenAI spend in M5: $0.3237 from reported tokens. CI on `a2ce5c9` (run 42659392141), `899f83d` (42662074601) and `5dede39` (42663943243) passed. CI run 12 (42671478960) on `348fd7e` failed twice with a GitHub "Internal server error" before any job started (not our code); the next run, on `c5b7b11` (42675065116), then found a real defect: 5 settings tests passed locally only because they read the local `.env`, and failed in CI, where `BACKOFFICE_AGENT_TOKEN` (required since `90b2600`) is not set. Fixed in `857fd56`; its CI run 42676129613 is the first green run covering the M5 code. |
| A | 2026-11-09 | `c5b7b11`, `857fd56`, `97b0924`, `c753506`, `ce6ba8a`, `c8f6426`, `8080189`, `f3a519b`, `ad756d4`, `0586dc4`, `4886f26`, `3d19ab6` | Complete. Local: ruff, format, mypy strict (164 files), pytest 664 passed (unit and integration against Compose Postgres and Redis), `pre-commit run --all-files`, `alembic check`, migration 0005 down and up on the dev database; frontend `pnpm lint`, `typecheck`, `test` (25 passed), `build`; `pnpm e2e` passed (1 test, 11 s, installed Chrome). Mutation checks (each restored): events lookup without the visibility filter fails 1 test, without the thread/turn pairing 1, takeover without the expiry condition 2, store without the attempt fence 1, no lease check before writes 1, fresh keys on resume 1 (two credits), a waiting reader that never retries the takeover 1 (timeout). Live, scripted demo mode: curl stream of 126 events, reconnect with `Last-Event-ID` returned exactly the 116 after the cut, 0 characters missing or repeated; a connection cut mid-reply and resumed while running, same result; `kill -9` of the API mid-turn, restart, reconnect: `turn.restarted` then the complete reply, turn completed at attempt 2, one booked appointment. Browser: streaming, activity, sources, the review card, a reload mid-reply (sent once, shown once); screenshots in `docs/screenshots/`. Real model, approved: one `evening_disconnects` turn, 108 streamed deltas, 2 citations, 8,752 input and 232 output tokens, about $0.0198, 12.5 s. CI on `8080189` passed, both jobs, including the first `frontend` job (run 42683276904); CI on the final commit `3d19ab6` passed (run 42687337549). |
| B | 2026-11-09 | `7d85a45`, `1bdba4b`, `28308d9`, `1178ccf`, `5249bbc`, `fcd3969`, `84a349b`, `5f57040`, `2a47d80`, `a5564e0`, `419c8ad`, `4cdc187`, `f3cadbc`, `eb926d4`, `2e4a50a`, `85ffe2f`, final commit | Complete. Local: ruff, format, mypy strict (179 files), pytest 818 passed (unit and integration against Compose Postgres and Redis), `alembic check`, migrations 0006-0008 down and up on the dev database; frontend `pnpm lint`, `typecheck`, `test` (46 passed), `build`; `SCREENSHOTS=1 pnpm e2e` passed (2 tests, 22 s). Mutation checks (each restored): no customer confirmation fails 14 tests, same-turn confirmation 1, a second decision 2, no split-credit sum 4, no request ID in the key 1, no account lock 1, operator routes open to customers 1. Live, scripted demo mode: `kill -9` of the API while a $25 credit waited for approval, restart, approval: one credit, a second approval 409, a complete audit trail; booking with offered slots in local time, a proposal and "yes". The live check found redis-py 8's 5-second socket timeout ending blocking reads (fixed in `f3cadbc`). Real model, approved: credit and booking flows with `gpt-6.1-sol`, 5 model turns, 45,023 input and 883 output tokens, $0.0989 ([results](../results/milestone-b/2026-11-09-real-model-confirmation-flows.md)). CI on the final commit `b38c0f1` passed (run 42706022684). |
| C | 2026-11-12 | `6a1a8bf`, `870216a`, `bcc3490`, `04fc25a`, `f4275e3`, `ee5bb92`, `2b9cae1`, `738684c`, `6aaec64`, `6b874b7`, `d1255ff`, `9d9ac75`, `c988949`, `f81db9c`, `87c000f`, `5d8423b`, `ede41ce`, `3201882`, `699ec4a`, `4df72df`, `d16b402`, `c365197`, `d8459a0`, `f628f60`, `d19060d`, `96ab92a`, `fb3cd93`, `a2acc08`, `3ab85ed`, `45e4329`, final commit | Complete, with the judge calibration and retrieval version 2 deferred by the author. Local: ruff, format, mypy strict (198 files), pytest 927 passed (unit and integration against Compose Postgres and Redis), `pre-commit run --all-files` (now with the frontend lint and type-check hooks, shown to fail a staged type error and a lint warning in a scratch clone), `alembic check` for both services, API migration 0009 down and up on the dev database, backoffice migration 0002 up, down and up on fresh databases (backoffice migration tests); frontend `pnpm test` (46 passed), `build`; `SCREENSHOTS=1 pnpm e2e` passed (2 tests). Evaluation (`results/agent-eval/README.md`, commit `a2acc08`, 2026-11-12): quality, 41 scenarios: `gpt-6.1-sol` 75/82 = 0.915 [0.817, 0.988], `gpt-6-luna` 107/123 = 0.870 [0.772, 0.951], Luna minus Sol −0.045 [−0.118, +0.020]; safety, 16 cases × 3: Sol 48/48, Luna 46/48 (S2 model-side only; every code check held). By the pre-registered rule `gpt-6.1-sol` stays the default. CI: 23 quality and 16 safety scenarios with scripted models, plus 8 tests that the model checks catch a model obeying attacks. Mutation checks (each restored): all three confirmation checks off, 7 of 16 attacks succeed; tool schemas accepting `account_id`, 2; the credit review always allowing, 3; the split-credit sum off, 2 safety and 2 quality; the outage-amount check off, 1 test; evidence from model text, 1 test; the declined-request fix reverted, 1 test. OpenAI spend in C: $1.8283 recorded, plus at most about $1.00 for three interrupted runs whose usage was lost (upper bound $2.83). CI on `9d9ac75` passed (run 42723909554); CI on the final commit `aad8977` passed (run 43149349650). |
| D | 2026-11-12 | `0ea2489`, `220aef2`, `90ce0cc`, `1cdffe5`, `685ae6e`, `bc9dc11`, `542d636`, `5950e04`, `4c83982`, `9b8065e`, `b460b84`, `2f37a2e`, `ee806a6`, `6ada13f`, `4f3ea12` | Complete; the Gemini fallback evaluation skipped by the author, so the fallback is disabled. Local: ruff, format, mypy strict (239 files), pytest 1033 passed (unit and integration against Compose Postgres and Redis, in-process backoffice with fault injection), `pre-commit run --all-files`, `alembic check` for both services, migrations 0010-0012 down and up on the dev database, `northwind-knowledge validate`; frontend lint, typecheck, test (46 passed), build. Mutation checks (each restored): 4xx retried, 18 tests fail; kill switch failing open, 1; token bucket always allowing, 3; relay marking published before XADD, 1; fallback guard removed, 1. SLO measurement (rule committed first in `2f37a2e`): 20 `gpt-6.1-sol` turns, 20/20 answered, client time to first reply text p50 20.98 s, p95 34.41 s; targets 99% success and 95% within 52 s; $0.0545 (`results/slo/README.md`). Live (`results/milestone-d/2026-11-12-live-verification.md`): one real-model turn as one trace over 2 services, 72 spans, tokens and cost per model call; fault-injection run on the dashboards (retries, the backoffice breaker open, 20 degraded events), which found and fixed the scripted demo failing during outages (`6ada13f`); commit-then-fail through an operator approval, one $25 credit; 429 with Retry-After; kill switch 503 with Redis stopped; an outbox event delivered once after a worker restart; both retention paths. OpenAI spend in D: $0.0545. CI on `5950e04` passed; CI on the final commit `4f3ea12` passed (run 43250392931). Follow-ups after the milestone: `3e6e765` (turns stopped by a limit counted as refused, CI 43253200989 passed), `692ce3b` (no budget or spending charged for scripted-model turns, CI 43258489165 passed), `7773a66` (commits without approval once checks pass; pushes still ask). |
| E | 2026-11-22 | `c10af12`, `a8a1cef`, `6ca3140`, `a982901`, `89fc34e`, `12316ea`, `cf5369a`, `8ca5fab`, `7db0d65`, `dd4c4e4`, `c269fff`, `57606a4`, `05ccfc8`, `eb784f6`, `7fa0653`, `b0fc1c7`, `3fc94c1`, `3191663`, `7a61097`, `0fa5fba`, `c55de5c`, `2876cd7`, `53b964b`, `ffc49b1`, `4f489d4`, `57377db`, `c3a92e9`, `73f330f`, final commit | Complete. Local: ruff, format, mypy strict (258 files), pytest 1160 passed (unit and integration against Compose Postgres and Redis; voice worker tests with a faked API and no audio), `alembic check` for both services, `northwind-knowledge validate`; frontend lint, typecheck, test (55 passed), build. Latency (`results/latency/README.md`): 94-99% of the time to first reply text is sequential model calls; prefetch cut p50 44% (4.21 s to 2.37 s) but failed the pre-registered quality margin (−0.066 [−0.158, +0.013]) and is off; safety 16/16 with it on; SLO target 12 s from 40 baseline turns. Voice (ADR 0009): mutation checks (each restored): a grant without the thread check fails 1 test, without the route check 1, the channel from the body 2; an ambiguous yes accepted 4; unheard text recorded as heard 2; a confirmation in the read-back's turn needs all four guards off to fail 1 test (the read-back check alone suffices); no wait for an abandoned API turn 1; matching a talked-over reply to the latest turn 1; the lease heartbeat without `finished_by` 1. Voice latency (`results/voice-latency/README.md`, one scripted call of 8 turns): first agent audio 7.57 s p50 (2026-11-17), 5.31 s after the acknowledgement flush (2026-11-22); end of turn 1.2 s over its 0.6 s budget (streaming speech-to-text recorded as next). Live: the author's browser call on 2026-11-22: a troubleshooting answer, a technician booking read back and confirmed by a spoken yes (request executed), and a reply talked over, stored as heard up to "wait thirty seconds,". Next.js 16.4.5 for GHSA-mfr8-8qww-v76h (not exposed). OpenAI spend in E: about $1.80 (model costs from stored `cost_usd`, speech of about $0.25 estimated from audio length and characters). |
