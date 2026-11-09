# Implementation plan

Living source of truth for scope, decisions and progress. Updated at the end of every milestone.

Last updated: 2026-11-09 (milestone 5).

## 1. Scope

Northwind Fiber Support Agent is a support agent for a fictional regional internet provider. Customers use text chat or real-time voice. The agent:

- diagnoses connectivity problems from a knowledge base of troubleshooting guides, plan terms and policies (retrieval with citations)
- answers account and billing questions using backoffice data (tool calling)
- reschedules technician appointments
- issues service credits and changes plans, requiring human approval above policy limits
- hands off to a human operator with a structured case summary

Operators use a console to approve or reject sensitive actions and review conversations. Business systems (accounts, billing, appointments, outage status) are a separate simulated backoffice service with its own database, idempotent write APIs and a fault-injection switch.

The project closes three gaps: owning production agentic systems, real-time conversational and voice AI, and Kubernetes deployment and operations. Evidence matters more than technology count: failure testing, evaluation history and measured results.

**All milestones are required**, including voice (M11) and cloud deployment (M13). If time runs short, depth is reduced within a milestone (each milestone lists how); no milestone is dropped.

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
| Redis (Streams) | Low-latency counters and buffers; Streams give consumer groups without running Kafka. | Proposed |
| LiveKit Agents | Open-source real-time voice agent framework with WebRTC transport. | Proposed |
| Next.js + TypeScript, pnpm | Familiar React framework with first-class Vercel hosting; pnpm for fast, strict installs. | Proposed (Next.js); Confirmed (pnpm) |
| OpenTelemetry, Grafana, Langfuse | Vendor-neutral telemetry; Langfuse adds LLM traces, cost and eval scores. | Proposed |
| Docker Compose, kind | Local Postgres/Redis; local Kubernetes identical in shape to the cloud cluster. | Confirmed (Docker Compose); Proposed (kind) |
| OpenTofu | Open-source infrastructure as code; reproducible create and teardown. | Proposed |
| GitHub Actions, GHCR | CI/CD and image registry next to the code. | Proposed |
| k6 | Scriptable load tests with thresholds. | Proposed |

## 4. Decisions

Statuses: Proposed (recommended, not yet confirmed), Confirmed, Open (no recommendation accepted yet). Confirmed decisions with lasting impact get a short ADR in `docs/adr/`.

| # | Decision | Options considered | Recommendation | Status | Settle by |
|---|---|---|---|---|---|
| 1 | Product domain | ISP support; generic e-commerce; banking | ISP support: natural mix of RAG, tools, approvals and voice | Confirmed | M1 |
| 2 | Agent orchestration | LangGraph + Postgres checkpoints; hand-written loop; other agent SDKs | LangGraph 1.2 with the Postgres checkpointer (own pool, schema `agent_checkpoints`, durability `sync`): five nodes (prepare, agent, policy_gate, tools, finalize); identity from the run context only; idempotency keys from thread and tool-call IDs; policy gate in code before every write. Crash-and-resume proven with a killed process. [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md) | Confirmed | M5 |
| 3 | Async messaging | Redis Streams + transactional outbox; Kafka; Postgres-only queue | Redis Streams + outbox: reliable without Kafka's operational weight | Confirmed | M1 |
| 4 | Database hosting | A: Neon Free (pgvector) + Redis in-cluster; B: DO Managed Postgres + Redis in-cluster | A (lean); see trade-offs below | Open | M13 |
| 5 | Backend hosting | A: Vercel + k3s on two Hetzner Cloud servers + OpenTofu + k3s built-in ingress; B: Vercel + DOKS + DO load balancer + OpenTofu | A (lean); see trade-offs below | Open | M13 |
| 6 | Observability | OpenTelemetry + Grafana Cloud + Langfuse; self-hosted Prometheus/Grafana | OTel + Grafana Cloud + Langfuse | Proposed | M9 |
| 7 | Voice pipeline | LiveKit Agents, cascaded (STT, LLM, TTS) vs speech-to-speech | LiveKit Agents; pipeline type decided by voice ADR | Proposed | M11 |
| 8 | Frontend | Next.js + TypeScript, two views; plain React SPA | Next.js, two views only | Proposed | M6 |
| 9 | LLM providers, embeddings, reranker | Primary + fallback from different providers; embeddings: OpenAI `text-embedding-3-small` or `-large` at several sizes; reranker or none | Embeddings: OpenAI `text-embedding-3-large` at 1536 dimensions, chosen by the pre-registered rule from dev MRR (+0.083 [+0.005, +0.160] over small); held-out did not confirm it (small +0.113 MRR), recorded as an open question. No reranker in M4. LLMs: primary `gpt-6.1-sol` (OpenAI, reasoning effort low), chosen by the pre-registered smoke-run rule: 15/15 against `gpt-6-luna` 12/15 on the deciding scenarios, both 6/6 on safety; $0.2952 against $0.0132 for 21 conversations (2026-11-09). A smoke test, not an evaluation: M8 revisits it. Fallback provider: M10. [ADR 0003](adr/0003-retrieval-design.md), [ADR 0004](adr/0004-agent-orchestration-and-tool-safety.md) | Confirmed (embeddings, primary LLM); Open (fallback LLM, reranker) | M10 (fallback) |
| 10 | Authentication | Built-in demo sessions + operator role; third-party auth provider | Built-in: opaque session tokens (only the SHA-256 hash stored), demo and operator roles, Argon2id operator passwords. [ADR 0001](adr/0001-session-tokens-and-cross-origin-auth.md) | Confirmed | M2 |
| 11 | Default branch | `main`, `master` | `main` | Confirmed | M0 |
| 12 | Python version | 3.12, 3.13 | 3.12 | Confirmed | M1 |
| 13 | Type checker | mypy strict, pyright | mypy strict | Confirmed | M1 |
| 14 | Frontend package manager | pnpm, npm | pnpm | Confirmed | M6 |
| 15 | Operator accounts | CLI command reading credentials from `.env`; signup endpoint | CLI command, no signup endpoint | Confirmed | M2 |
| 16 | CI commit-message check | Run `.githooks/commit-msg` in CI; local hook only | Run in CI | Confirmed | M1 |
| 17 | LLM spend before M13 | Allowed with a provider-side monthly cap; none until M13 | Allowed with cap | Confirmed | M4 |
| 18 | Cross-origin design | Cookie (needs same-site domain) vs bearer token; CORS policy; SSE across origins (`EventSource` cannot send headers, so bearer needs fetch-based streaming or a short-lived stream token) | Bearer token in the `Authorization` header, works with or without a domain; explicit CORS origin list, no wildcard, no credentials mode; SSE through `fetch` streaming (M6). [ADR 0001](adr/0001-session-tokens-and-cross-origin-auth.md) | Confirmed | M2 |
| 19 | Langfuse hosting | Local (Docker Compose) vs Langfuse Cloud | None yet | Open | M9 |
| 20 | LiveKit server | Local `livekit-server` vs LiveKit Cloud | None yet | Open | M11 |
| 21 | STT and TTS providers | Depends on 7 and 9 | None yet | Open | M11 |
| 22 | Postgres under kind | In-cluster Postgres vs Compose outside the cluster | None yet | Open | M12 |
| 23 | OpenTofu state backend | Local file (backed up manually) vs object storage (Hetzner Object Storage, DO Spaces) | None yet | Open | M13 |
| 24 | Own a domain | Buy one vs provider subdomains | Optional; see trade-off below | Open | M13 |
| 25 | Postgres version | Local Postgres 18 (pgvector image) vs 17 | Postgres 18 locally; schema and queries stay compatible with Postgres 17, avoiding PG18-only features such as built-in `uuidv7()`, until decision 4 confirms the cloud version | Confirmed | M13 |
| 26 | Database access | SQLAlchemy 2 async ORM + Alembic with psycopg 3 or asyncpg; raw SQL | SQLAlchemy + Alembic with psycopg 3. Verified 2026-11-08 against the `langgraph-checkpoint-postgres` README (Context7): the LangGraph checkpointer depends on psycopg 3, but needs its own connection or pool (`autocommit=True`, `row_factory=dict_row`) and creates its tables with `.setup()`, outside Alembic. One driver, two pools from M5. | Confirmed | M2 |
| 27 | Backoffice boundary and write contract | Tables in the API database; separate service sharing the database; separate service and database | Separate service with its own database, scoped service tokens, `Idempotency-Key` stored in the same transaction as the side effect, hard limits enforced by the backoffice. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) | Confirmed | M3 |
| 28 | Fault-injection rule store | Process memory; Postgres; Redis | Redis: shared by all replicas, atomic counters, no extra load on the database under test. [ADR 0002](adr/0002-backoffice-boundary-and-idempotency-contract.md) | Confirmed | M3 |
| 29 | Demo session to sandbox account link | Which scenario a demo session gets (fixed, chosen by the customer, random); where the mapping lives (API session row, backoffice) | Each demo session gets a new sandbox, provisioned before any API write; the request may name a scenario (validated against the backoffice's list), otherwise random. The account ID lives on the API `users` row and is never returned to the client. The API holds a provisioner token (scenarios and sandboxes only), never the admin token. | Confirmed | M5 |
| 30 | Retrieval method and default | Keyword (Postgres full-text), vector (pgvector), hybrid (rank fusion); chunk header on or off | Vector search with contextual header, exact search, no index. Dev: vector beats hybrid (MRR +0.159 [+0.064, +0.260]) and keyword (+0.277); header on beats off (+0.111). Held-out confirms vector over hybrid and keyword. Hybrid, recommended in the brief, did not win. [ADR 0003](adr/0003-retrieval-design.md) | Confirmed | M4 |

**Decisions 4 and 5, trade-offs**

- Option A (lean, preferred): lowest monthly cost, and operating the cluster yourself is direct Kubernetes evidence. Trade-offs: the k3s control plane is self-managed and not highly available (one server); you own patching, upgrades and backups; Neon Free compute suspends when idle, so cold starts distort latency measurements unless load tests warm it first and cold starts are reported separately; no managed-Kubernetes brand name on the CV.
- Option B: managed and optionally highly available control plane, managed Postgres with automated backups, recognisable product names. Trade-offs: higher monthly cost and a paid load balancer.
- Both: Kubernetes manifests from M12 use standard resources (Deployment, Service, Ingress) with no provider-specific annotations, so either option can be chosen at M13.

**Decision 24, trade-off.** Owning a domain costs a yearly fee but allows `app.` and `api.` subdomains, same-site cookies, clean TLS and stable public URLs. Without one, the frontend and API live on different provider subdomains, which forces cross-site token handling (bearer tokens) and gives less professional URLs.

## 5. Milestones

Every milestone ends the same way: verification output shown, docs and Progress updated, `git status` and a secret/attribution scan, then proposed commit messages. Each commit is one logical change (usually one to three per milestone), proposed separately and made only after approval.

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

### M6. Streaming and frontend v1

- Goal: a customer can chat in the browser with streamed answers and citations.
- Deliverables: SSE endpoint with event IDs and resume (Redis buffer, Postgres fallback); Next.js app (pnpm) with the customer chat view and citations.
- Acceptance: interrupting and reconnecting a stream with `Last-Event-ID` (or the M2-chosen equivalent) continues without duplicate or missing tokens (test); a lost Redis buffer falls back to persisted messages (test); frontend lint, type check and build pass.
- Verification: pytest; `pnpm lint`, `pnpm typecheck`, `pnpm build`; manual browser check.
- Manual steps: browser check of the chat flow.
- Reduced depth if needed: minimal styling.
- Note: the frontend keeps the `client_message_id` of an unacknowledged message in `sessionStorage`, so a retry after a page reload reuses the same ID instead of creating a duplicate message.
- Commits: resumable SSE; frontend chat.

### M7. Human approval

- Goal: sensitive actions pause for an operator and resume safely.
- Deliverables: policy limits (`agent_core.policy`, threshold defined in M4); LangGraph interrupts for over-limit credits and plan changes; approval API; operator console view; append-only audit log.
- Requirement from the knowledge base (M4 review): the credit policy says split credits for the same problem count as one combined credit. The approval check must therefore compare the sum of the requested credit and the credits already issued for the same conversation or the same problem within a recent window (window length decided in M7) against the threshold, not only the single amount.
- Acceptance: an over-limit credit pauses and executes only after approval (test); two credits that are each under the threshold but together exceed it for the same conversation or problem within the window pause for approval (test), while the same amounts for unrelated problems or outside the window do not (test); rejection ends with a customer-facing explanation (test); a duplicate approval does not execute twice (test); every decision has an audit row with actor and timestamp.
- Verification: pytest; manual console walkthrough.
- Reduced depth if needed: console shows pending approvals only, without conversation review.
- Commits: interrupts and approval API; operator console; audit log.

### M8. Evaluation harness

- Goal: repeatable quality measurement locally and in CI.
- Deliverables: agent scenario suite; LLM judge with a calibration set and agreement measured against human labels; prompt-injection suite; deterministic subset in CI using the fake LLM; retrieval question set version 2 (larger, reviewed, with its own held-out split) to revisit the open embedding-model question from ADR 0003; `docs/evaluation.md` updated.
- Acceptance: one command runs each suite and stores results with date, commit and config; judge agreement reported with the label count; CI runs the deterministic subset and fails on regression.
- Verification: suite outputs; CI run.
- Manual steps: label the judge calibration examples.
- Reduced depth if needed: smaller calibration set, with its size stated.
- Commits: scenario suite; judge and calibration; injection suite and CI.

### M9. Observability

- Goal: every turn is traceable across services with cost visible.
- Deliverables: OpenTelemetry traces and metrics across api, agent_core, backoffice, worker; Langfuse LLM traces with token cost; dashboards for latency, errors, cost per conversation.
- Acceptance: one chat turn yields one connected trace across services; Langfuse shows the turn with token counts; dashboards render from real local traffic.
- Verification: screenshots or exported dashboard JSON; trace IDs.
- Manual steps: decide decision 19; create Grafana Cloud and, if cloud, Langfuse accounts; keys in `.env`.
- Reduced depth if needed: one dashboard.
- Commits: tracing; LLM observability; dashboards.

### M10. Reliability

- Goal: the system degrades predictably under failure.
- Deliverables: timeouts and retries with backoff; model fallback; rate limits; per-session and global token budgets with a kill switch; transactional outbox and worker; sandbox session cleanup; fault-injection tests against the backoffice.
- Acceptance: with backoffice error rate set, writes complete exactly once via the outbox (test); primary model outage switches to fallback (test); budget exhaustion returns a clear error and stops LLM calls (test); rate limit returns 429 with `Retry-After` (test).
- Verification: pytest including fault-injection suite.
- Reduced depth if needed: fewer fault scenarios, documented.
- Commits: timeouts, retries, fallback; limits and budgets; outbox and worker.

### M11. Voice

- Goal: a customer can talk to the same agent in real time, with measured latency.
- Deliverables: voice ADR (cascaded vs speech-to-speech, providers); LiveKit Agents worker using `agent_core`; voice view in the frontend; latency instrumentation (end of speech to first audio); voice tests.
- Acceptance: a voice session completes a billing question end to end; latency per stage recorded over a stated number of runs with the command and date; barge-in (interrupting the agent) handled.
- Verification: test output; latency measurements; manual call.
- Manual steps: decide decisions 7, 20, 21; create accounts if cloud; keys in `.env`.
- Reduced depth if needed: one pipeline variant, no comparison.
- Commits: voice ADR; worker; frontend voice view and instrumentation.

### M12. Containers and local Kubernetes

- Goal: the full system runs on a local kind cluster the same way it will in the cloud.
- Deliverables: Dockerfiles (multi-stage, non-root); kind cluster config; manifests (Deployments, Services, Ingress, ConfigMaps, Secrets from local files); liveness and readiness probes; graceful shutdown; resource requests and limits.
- Acceptance: one command creates the cluster and deploys; all pods ready; chat works through the ingress; deleting a pod mid-stream lets the client resume; SIGTERM drains in-flight requests (test or recorded drill).
- Verification: `kubectl get pods`, rollout output, drill notes.
- Manual steps: install kubectl and kind; decide decision 22.
- Reduced depth if needed: raw manifests without Helm or Kustomize overlays.
- Commits: Dockerfiles; manifests and kind; probes and shutdown.

### M13. Cloud deployment and CD

- Goal: a public URL running on real infrastructure, reproducible from code.
- Deliverables: OpenTofu for the chosen option (A: Hetzner servers, network, firewall, k3s install, ingress and TLS through k3s built-in ingress; B: DOKS, load balancer, managed Postgres); secrets handling; deploy pipeline building images to GHCR and rolling out; Vercel frontend; teardown command; `docs/deployment.md`.
- Acceptance: `tofu apply` from scratch produces a working environment; `tofu destroy` removes it; a merged change deploys automatically; rollback procedure tested once; no secret in the repository or images.
- Verification: apply and destroy output; pipeline run; public URL check.
- Manual steps: decide decisions 4, 5, 23, 24; create provider accounts and API tokens; set billing alerts; create the Vercel project; optional domain and DNS.
- Reduced depth if needed: manual approval step instead of fully automatic deploy.
- Commits: OpenTofu; deploy pipeline; frontend hosting and docs.

### M14. Load testing and game days

- Goal: published, reproducible performance and failure results.
- Deliverables: k6 scripts with thresholds; autoscaling tuned from measurements; failure drills (pod loss, Redis loss, backoffice faults, model outage) with write-ups; `docs/operations.md` with runbook.
- Acceptance: each result recorded with script, environment, date and raw output; each drill has hypothesis, procedure, observation and follow-up.
- Verification: k6 output; drill write-ups.
- Manual steps: install k6; approve any extra cloud spend for the test window.
- Reduced depth if needed: one game day instead of several.
- Commits: load tests; game days and runbook.

### M15. Final documentation and polish

- Goal: a repository a reviewer can understand in ten minutes.
- Deliverables: README with real status, architecture diagram, results with sources; docs consistency pass; demo instructions.
- Acceptance: every number in docs links to a recorded run; docs match the code; a fresh clone follows `docs/development.md` successfully.
- Commit: `docs: final documentation pass`.

## 6. Documentation schedule

| When | Document |
|---|---|
| M0 | `CLAUDE.md`, `README.md`, `docs/implementation-plan.md`, `.env.example` (header only) |
| M1 | `docs/development.md`: local setup, tools, environment variables, hook setup |
| M2 onward | `docs/architecture.md`, updated as components become real |
| On each confirmed significant decision | `docs/adr/NNNN-title.md`, short |
| M4 and M8 | `docs/evaluation.md` |
| M5 onward | `docs/testing.md`, only if testing conventions outgrow a few lines in `CLAUDE.md` |
| M13 | `docs/deployment.md`: hosting, configuration, secrets, update and rollback |
| M14 | `docs/operations.md`: runbook and game-day write-ups |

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
- [ ] M10: choose the fallback LLM provider; key in `.env`; spending limit
- [ ] M8: label the judge calibration examples
- [ ] M9: create Grafana Cloud account; Langfuse Cloud account if chosen; keys in `.env`
- [ ] M11: LiveKit Cloud account if chosen; STT/TTS provider accounts; keys in `.env`
- [ ] M12: install kubectl and kind
- [ ] M13: install OpenTofu
- [ ] M13: create a Hetzner Cloud or DigitalOcean account (per decision 5), API token and billing alert
- [ ] M13: create a Neon account (option A)
- [ ] M13: create the Vercel project
- [ ] M13: confirm GHCR package visibility
- [ ] M13 (optional): buy a domain and configure DNS
- [ ] M14: install k6

## 8. Estimated cloud cost

**Estimates only, to be verified at provisioning time.** Prices are list prices from vendor pages fetched on 2026-11-08, excluding VAT and taxes. Quantities are planning assumptions, not measurements. LLM usage is bounded by the provider-side cap, not estimated here.

| Item | Option A | Option B | Source |
|---|---|---|---|
| Kubernetes control plane | k3s on 1 Hetzner CX23 (2 vCPU, 4 GB): EUR 5.99/mo | DOKS control plane: free (HA add-on USD 40/mo, not planned) | hetzner.com/cloud/cost-optimized; digitalocean.com/pricing/kubernetes |
| Worker capacity | 1 Hetzner CX23: EUR 5.99/mo (CAX11 ARM: EUR 6.49/mo) | DOKS basic nodes from USD 12/mo each; node count TBD from M12 resource requests | same |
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
| `POST /v1/sessions/demo` is unauthenticated and not rate-limited, so anyone who can reach the API can create users and sessions without limit. | Nothing is publicly reachable before M13. | M10 (rate limits) |
| Expired demo users and sessions stay in the database; expiry is enforced on every request, but rows are not deleted. | Small data volumes before public deployment. | M10 (sandbox session cleanup in the worker) |
| Bearer tokens are readable by frontend JavaScript (XSS exposure). | Short-lived, revocable tokens kept out of local storage; see ADR 0001. | Revisit if a domain is bought (decision 24) |
| Backoffice sandbox accounts accumulate: nothing deletes them automatically, including the sandboxes of expired demo sessions (one per session from M5). | Admin delete and (when enabled) reset exist; data volumes are small. | M10 (cleanup job in the worker) |
| Backoffice idempotency keys are never deleted; the contract promises at least 7 days. | Keeping them longer only lengthens the protection. | M10 (cleanup job) |
| Business-rule rejections are not stored under the idempotency key, so a retried 4xx is evaluated again and may succeed later. | Intended: nothing happened, so there is nothing to replay. | M10: the retry policy must never retry 4xx automatically, only timeouts and 5xx |
| Settings, error format, readiness runner and test database helpers are duplicated between the API and the backoffice. | Cheaper than a premature shared package for two services. | Revisit when a third service needs them |
| An agent turn whose process died stays `running` until its deadline plus 30 seconds; then a retry or the next message marks it failed with an apology. No other process takes it over, and its unfinished graph run is completed only by the thread's next message. | Turns are short and nothing is lost: the next turn finishes the run with its original idempotency keys and shows its outcome. | M6 (turn lease and takeover, with streaming) |
| The combined-credit rule counts credits within one conversation only. | Covers split requests in one chat; credits across conversations are still capped by the backoffice's $100 per 30 days. | M7 (same problem across conversations within a window) |
| The chat model client retries once; there is no retry policy or provider fallback. | A failed turn gets an apology and the next message resumes it. | M10 |
| `regex` is constrained to its September release (root `pyproject.toml`): three releases came out 2026-11-07..09. | Supply-chain caution for a transitive dependency of `tiktoken`. | Revisit at M6 |

## 10. Progress

Current milestone: M5 (complete; push and CI pending). Next: M6.

| Milestone | Date | Commit | Verification summary |
|---|---|---|---|
| M0 | 2026-11-08 | `541c403` | Complete. See M0 acceptance; results reported in session |
| M1 | 2026-11-08 | `9eca851`, `537c761`, `d0d927a`, `187088d` | Complete. Local: clean `uv sync`, ruff, mypy strict, pytest (3 passed), `pre-commit run --all-files`, `.githooks/pre-commit`, fake private key caught by detect-private-key and gitleaks, Compose services healthy with `vector` available. CI run on `187088d` passed (59 s). |
| M2 | 2026-11-08 | `9a339a1`, `cdde66a`, `a3a7592`, `b0b93f4`, `e94a411` | Complete. Local: ruff, format, mypy strict, pytest (94 passed: unit and integration against Compose Postgres and Redis), `pre-commit run --all-files`, `alembic check`; `alembic upgrade head`, `downgrade base`, `upgrade head` on the dev database; uvicorn with curl: `/readyz` 200, 503 with Redis stopped, 200 after restart; demo session, thread, message, identical retry (same message, 200), one message listed, logout then 401; another customer 404, operator reads (200) but cannot write (403); `create-operator` and operator login. Concurrency tests checked by mutation (removing `ON CONFLICT` fails 3 tests; a never-committing transaction fails in 3.4 s on `lock_timeout`). CI on `cdde66a` passed; CI on `e94a411` passed. |
| M3 | 2026-11-09 | `0710df4`, `1a968c6`, `fd85673`, `fb2458d`, `609326b`, `ac05b99`, `14081ab`, `28827f5` | Complete. Local: ruff, format, mypy strict (79 files), `pre-commit run --all-files`, pytest 273 passed (all services; backoffice unit and integration against Compose Postgres and Redis). Migrations: upgrade, downgrade, upgrade on fresh scratch databases for both services (tests), `alembic check` clean for both, backoffice dev database downgraded and upgraded. Live on :8001: `evening_disconnects` sandbox, 82 events over 14 days, 41 disconnects all between 19:00 and 23:00 local (2-4 per evening); credit 201, identical retry 201 replayed with one row, same key with another amount 409; 5001 cents 422 `credit_exceeds_single_limit`; agent token on an admin route 403; with faults on, `commit_then_fail` 503 with the credit committed, retry 201 replayed, still one credit; with faults off, control routes 404. Mutation checks: claim committed apart from the side effect fails 5 tests; slot lock and seat index removed fails 2; a changed field limit fails the contract snapshot test. CI on `fd85673` passed; CI on `14081ab` passed (run 42621089928). Follow-up `28827f5` restricts GitHub CLI use in `.claude/settings.json`: read-only `gh` commands are not restricted; `gh api`, `gh pr create`/`merge`/`close`, `gh workflow run` and `gh release` ask first; `gh auth token`/`login`/`logout`/`refresh`, token-printing `gh auth status`, `gh repo delete`/`edit`, `gh secret`, `gh variable`, SSH and GPG key commands, and `gh api` with a method, field or input flag are denied. |
| M4 | 2026-11-09 | `122130f`, `ad835d2`, `a669b0e`, `748c625`, `ddb4442`, `368dbd8`, `fe5ff5a`, `d5169fc`, `7640349`, `a65ad4d` | Complete. Local: ruff, format, mypy strict, pytest 424 passed (unit and integration against Compose Postgres and Redis), `pre-commit run --all-files`, `alembic check` with the knowledge tables. Knowledge base: 62 documents, `northwind-knowledge validate` passes; a deliberate Fiber 300 price of $49 fails with 3 problems and passes after restoring. Ingestion (OpenAI, 2026-11-09): 417 chunks per model and profile, e.g. 49,119 tokens for `text-embedding-3-large` at 1536; every immediate rerun 0 calls. Evaluation: 103 AI-drafted questions reviewed by the author; 6 dev runs and 1 held-out run in `results/retrieval/`, all at clean commits. Vector search beats keyword and hybrid on dev and held-out; default `text-embedding-3-large` at 1536 by the pre-registered rule; held-out favoured small on MRR (open question, ADR 0003). Total OpenAI cost $0.0159 from reported tokens. Exact search 3.6-12.1 ms median per query. CI on `748c625` passed (run 42631104529); CI on `a65ad4d` passed (run 42642990733). |
| M5 | 2026-11-09 | `a38ddcd`, `e4f2ccf`, `b37fec7`, `a2ce5c9`, `899f83d`, `5dede39`, `f2141d9`, `352c4af`, `90b2600`, `2d5b4b4`, `308f46e`, `3b1cbb5`, `76274fa`, final commit (hash recorded at M6 start) | Complete. Local: ruff, format, mypy strict (152 files), pytest 605 passed (unit and integration against Compose Postgres and Redis, in-process backoffice), `pre-commit run --all-files`, `alembic check`; migrations 0003 and 0004 up, down, up on the dev database; `setup-checkpoints` run twice. Mutation checks (each restored): tools using a model-supplied `account_id` fail 32 tests, an API context with another account 4, gate bypass 5, random idempotency keys 5, durability `exit` 2 (process-kill tests), a retry that re-runs the agent 5. Crash and resume: after commit and before send, with an exception and with a killed child process; same key, one credit. Smoke run (criteria committed first, 3 repetitions): `gpt-6-luna` 12/15 deciding, 6/6 safety, $0.0132; `gpt-6.1-sol` 15/15, 6/6, $0.2952; default `gpt-6.1-sol`. Live API conversation on `evening_disconnects`: cites `evening-disconnects`, uses the connection history; retry 200 with one turn; $0.0153. OpenAI spend in M5: $0.3237 from reported tokens. CI on `a2ce5c9` (run 42659392141), `899f83d` (42662074601) and `5dede39` (42663943243) passed; CI on the final commits to be confirmed after push. |
