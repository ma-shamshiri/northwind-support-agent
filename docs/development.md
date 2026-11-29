# Development

Local setup, checks and infrastructure. Commands run from the repository root.

## Prerequisites

| Tool | Version | Notes |
|---|---|---|
| git | any recent | |
| [uv](https://docs.astral.sh/uv/) | 0.13.7 or later | Enforced by `required-version` in `pyproject.toml`. uv installs Python 3.12 itself if missing. Update with `uv self update`. |
| Docker with Compose v2 | any recent | Local Postgres and Redis, image builds, the k3d cluster. |
| kubectl | 1.36 | Local Kubernetes only (milestone F). |
| [k3d](https://k3d.io) | 5.9 | Local Kubernetes only; the k3s version is pinned in `deploy/k8s/cluster.sh`. |
| Node.js | 24 (`frontend/.nvmrc`) | Frontend only. |
| pnpm | 11.15.1 (`packageManager` in `frontend/package.json`) | Frontend only. |
| Google Chrome | any recent | Only for the end-to-end test; Playwright's own Chromium works too. |

## First-time setup

```sh
git clone git@github.com:ma-shamshiri/northwind-support-agent.git
cd northwind-support-agent
git config core.hooksPath .githooks   # enables the pre-commit and commit-msg hooks
uv sync                               # creates .venv with all workspace packages and dev tools
cp .env.example .env                  # local-only values; edit if ports clash
```

## API service

The API reads its configuration from environment variables and `.env` (see `.env.example`). `DATABASE_URL` must use the psycopg driver and the Postgres host port from `.env`, for example `postgresql+psycopg://northwind:<password>@127.0.0.1:5432/northwind`.

Demo sessions need the backoffice running (see [Backoffice service](#backoffice-service)) at `BACKOFFICE_URL`, and `BACKOFFICE_PROVISIONER_TOKEN` set in `.env`; without it, `POST /v1/sessions/demo` returns 503. The agent's tools use `BACKOFFICE_AGENT_TOKEN`. Agent replies need `OPENAI_API_KEY` (paid: every message calls the chat model and embeds the search queries) and an ingested knowledge base ([Ingestion](#ingestion)); without the key the API starts, but messages get 503 `agent_unavailable`.

```sh
docker compose up -d                                              # Postgres and Redis
uv run alembic upgrade head                                       # schema
uv run northwind-api setup-checkpoints                            # the agent's checkpoint tables
uv run uvicorn --factory northwind_api.main:create_app --reload   # http://127.0.0.1:8000
curl http://127.0.0.1:8000/healthz                                # liveness
curl http://127.0.0.1:8000/readyz                                 # readiness: Postgres and Redis
```

A short session against the running API:

```sh
TOKEN=$(curl -s -X POST http://127.0.0.1:8000/v1/sessions/demo -H 'Content-Type: application/json' \
  -d '{"scenario":"evening_disconnects"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["token"])')
THREAD=$(curl -s -X POST http://127.0.0.1:8000/v1/threads -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d '{"title":"No connection"}' | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -s -X POST "http://127.0.0.1:8000/v1/threads/$THREAD/messages" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d "{\"client_message_id\":\"$(python3 -c 'import uuid; print(uuid.uuid4())')\",\"content\":\"My internet keeps dropping in the evenings.\"}"
curl -s -X DELETE http://127.0.0.1:8000/v1/sessions/current -H "Authorization: Bearer $TOKEN"
```

Leave out the body to get a random scenario. `curl -s http://127.0.0.1:8000/v1/me -H "Authorization: Bearer $TOKEN"` shows which one.

The message response holds the customer message and the agent's replies, with their kind and citations. One such turn with `gpt-6.1-sol` cost $0.0153 (6,611 input and 210 output tokens, 2026-11-09). Sending the same body again (same `client_message_id`) returns the stored reply without calling the model. Agent settings (`AGENT_MODEL`, `AGENT_REASONING_EFFORT`, limits and timeouts) are listed in `.env.example`.

### Streaming and resuming with curl

`-N` turns off curl's buffering, so events print as they arrive ([event types](architecture.md#streaming)):

```sh
curl -N -X POST "http://127.0.0.1:8000/v1/threads/$THREAD/messages" -H "Authorization: Bearer $TOKEN" \
  -H 'Accept: text/event-stream' -H 'Content-Type: application/json' \
  -d "{\"client_message_id\":\"$(python3 -c 'import uuid; print(uuid.uuid4())')\",\"content\":\"My internet drops every evening\"}"
# Copy turn_id from the first event and the id: of any event, then continue after it:
curl -N "http://127.0.0.1:8000/v1/threads/$THREAD/turns/<turn_id>/events" \
  -H "Authorization: Bearer $TOKEN" -H 'Last-Event-ID: <id>'
```

### Action requests with curl

A credit above $10, confirmed with the button and approved by an operator (scripted demo mode, below; `$OPERATOR_TOKEN` from `POST /v1/sessions/operator`):

```sh
REQUEST=$(curl -s -X POST "http://127.0.0.1:8000/v1/threads/$THREAD/messages" -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' -d "{\"client_message_id\":\"$(python3 -c 'import uuid; print(uuid.uuid4())')\",\"content\":\"Can I get a credit for all this trouble?\"}" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["replies"][-1]["action_request_id"])')
curl -s -X POST "http://127.0.0.1:8000/v1/threads/$THREAD/action-requests/$REQUEST/confirm" -H "Authorization: Bearer $TOKEN"
curl -s http://127.0.0.1:8000/v1/operator/action-requests -H "Authorization: Bearer $OPERATOR_TOKEN"
curl -s -X POST "http://127.0.0.1:8000/v1/operator/action-requests/$REQUEST/decision" \
  -H "Authorization: Bearer $OPERATOR_TOKEN" -H 'Content-Type: application/json' -d '{"decision":"approve"}'
curl -N "http://127.0.0.1:8000/v1/threads/$THREAD/events" -H "Authorization: Bearer $TOKEN"   # live announcements
```

Requests waiting too long expire when read or decided; `uv run northwind-api expire-action-requests` expires all overdue ones (safe to repeat). The durations are `ACTION_CONFIRMATION_TTL_SECONDS` (30 minutes) and `ACTION_APPROVAL_TTL_SECONDS` (24 hours), optional settings in `.env.example`.

### Scripted demo mode

For frontend work without OpenAI calls, run the API with canned conversations and keyword search:

```sh
AGENT_SCRIPTED_DEMO=true CORS_ALLOWED_ORIGINS='["http://localhost:3000"]' \
  uv run uvicorn --factory northwind_api.main:create_app --timeout-graceful-shutdown 25
```

Set on the command line, the variables apply to this process only; to make it the local default, put them in `.env`. It needs the knowledge base ingested (`--provider fake` is enough). The canned conversations match keywords: evening drops, an outage in the area, the bill, a credit ($25: proposed, then waits for an operator once confirmed), a technician visit (offers two slots, proposes the one the customer picks), anything else gets a clarifying question. "Yes" or "no" answers the pending proposal. `GET /v1/config` reports the mode. Never use it for real customers.

`--timeout-graceful-shutdown` bounds how long uvicorn waits for open event streams at shutdown; running turns then get `SHUTDOWN_GRACE_SECONDS` (20) before their leases are released for another process. The turn settings (`TURN_LEASE_SECONDS`, `STREAM_BUFFER_TTL_SECONDS`, `SHUTDOWN_GRACE_SECONDS`) are in `.env.example`.

### Agent evaluation

The agent evaluation (milestone C, `northwind_api.evaluation`) replaces the M5 `agent-smoke` runner; the smoke results stay in `results/agent-smoke/`. Method and results: [evaluation.md](evaluation.md).

```sh
uv run northwind-api agent-eval prepare                       # evaluation databases; calls nothing
uv run northwind-api agent-eval prepare --embed               # embeds text no database has yet (small, PAID)
uv run northwind-api agent-eval estimate --suite quality --repetitions 3 --per-turn 0.012
uv run northwind-api agent-eval run --suite quality --model gpt-6-luna --repetitions 3   # PAID; needs approval
uv run northwind-api agent-eval run --suite quality --model gpt-6-luna --repetitions 3 --resume results/agent-eval/<run>   # after a stop
uv run northwind-api agent-eval report results/agent-eval/<run>       # rewrite summary.md, calls nothing
uv run northwind-api agent-eval compare <run A> <run B> --out <file>  # paired comparison, calls nothing
```

- `prepare` creates `northwind_eval` and `northwind_eval_injected` next to `DATABASE_URL` (same server and credentials), migrates them, creates the checkpoint tables and ingests the knowledge base. The second also gets `evals/agent/injected_documents/`. Vectors the development database already has are copied, not re-embedded.
- `run` needs a clean working tree (results excepted), the backoffice at `BACKOFFICE_URL` and `OPENAI_API_KEY`. It writes `results/agent-eval/<UTC>_<suite>_<model>_<commit>/` (`config.json`, `conversations.jsonl`, `summary.md`). Each finished conversation is appended and flushed at once; `--resume` continues an interrupted run in its folder, skipping recorded conversations, and refuses another commit or other scenario files.
- The judge commands (`calibration-sample`, `judge`, `agreement`) exist but have never been run; see evaluation.md.
- The scripted CI subset (`services/api/tests/integration/test_agent_eval_scripted.py`) runs the same scenarios and checks with a scripted model and no API key, as part of `uv run pytest`.

`--factory` tells uvicorn to call `create_app()` to build the app, so settings are read when the server starts, not when the module is imported. `--reload` restarts the server on code changes; leave it out to run as in production. The interactive API documentation is at `http://127.0.0.1:8000/docs`.

### Operator accounts

Operators are created only from the command line, never through the API. Set `OPERATOR_EMAIL` and `OPERATOR_PASSWORD` (at least 12 characters) in `.env`, apply migrations, then:

```sh
uv run northwind-api create-operator
```

It prints `Created operator <email>.` (exit 0); if the account exists it exits 1, and with invalid settings it exits 2. The password is never printed. Log in with `POST /v1/sessions/operator`, or in the console at `http://localhost:3000/console`. `--replace-password` sets a new password for an existing operator and revokes their sessions (the end-to-end test uses it for its own operator).

## Backoffice service

The backoffice (`services/backoffice`) simulates the provider's business systems and is called by other services with a bearer service token, never by browsers. It reads only `BACKOFFICE_*` variables (see `.env.example`), so it never picks up the API's settings by accident.

Each service token needs a random value of at least 32 characters, and the two must differ. Generate one per token and paste it into `.env`:

```sh
python3 -c "import secrets; print(secrets.token_urlsafe(32))"
```

```sh
uv run uvicorn --factory northwind_backoffice.main:create_app --port 8001 --reload   # http://127.0.0.1:8001
curl http://127.0.0.1:8001/healthz                                                   # liveness, no token
curl http://127.0.0.1:8001/readyz                                                    # readiness: Postgres
```

### Backoffice database

The backoffice has its own database, `northwind_backoffice`, on the same local Postgres. The Postgres image creates databases only when its volume is first initialised, so this one is created with a command that is safe to repeat:

```sh
uv run northwind-backoffice create-database                       # creates it if missing
uv run alembic -c services/backoffice/pyproject.toml upgrade head  # backoffice migrations
```

The backoffice migrations have their own Alembic configuration, `[tool.alembic]` in `services/backoffice/pyproject.toml`, selected with `-c`; every command in the migrations table below works for the backoffice with `-c services/backoffice/pyproject.toml` added (the connection comes from `BACKOFFICE_DATABASE_URL`). The test database (`BACKOFFICE_TEST_DATABASE_URL`) needs no command: the test setup creates it.

Every `/v1` route requires `Authorization: Bearer <token>`. `BACKOFFICE_AGENT_TOKEN` opens the business routes the agent's tools use; `BACKOFFICE_ADMIN_TOKEN` opens all `/v1/admin` routes; `BACKOFFICE_PROVISIONER_TOKEN` opens only the scenario and sandbox routes (the API uses it for demo sessions). A token used outside its scope gets 403; a missing or unknown token gets 401. The interactive API documentation is at `http://127.0.0.1:8001/docs`.

### Sandbox accounts

All backoffice data is sandbox data: each sandbox is one account, with its own service area, created from a scenario template (`GET /v1/admin/scenarios` lists them). With the two tokens exported in your shell as `AGENT` and `ADMIN` (for example `export ADMIN=...` pasted by hand; never commit them):

```sh
curl -s -X POST http://127.0.0.1:8001/v1/admin/sandboxes -H "Authorization: Bearer $ADMIN" \
  -H 'Content-Type: application/json' -d '{"scenario":"evening_disconnects"}'      # -> {"account_id": "...", ...}
ACCOUNT=<account_id from the response>
curl -s http://127.0.0.1:8001/v1/accounts/$ACCOUNT -H "Authorization: Bearer $AGENT"
curl -s http://127.0.0.1:8001/v1/accounts/$ACCOUNT/devices -H "Authorization: Bearer $AGENT"
curl -s -X DELETE http://127.0.0.1:8001/v1/admin/sandboxes/$ACCOUNT -H "Authorization: Bearer $ADMIN"
```

Writes need an `Idempotency-Key`; reuse the same key to retry safely:

```sh
INVOICE=<an invoice id from GET /v1/accounts/$ACCOUNT/invoices>
KEY=$(python3 -c 'import uuid; print(uuid.uuid4())')
curl -s -X POST http://127.0.0.1:8001/v1/accounts/$ACCOUNT/credits -H "Authorization: Bearer $AGENT" \
  -H "Idempotency-Key: $KEY" -H 'Content-Type: application/json' \
  -d "{\"amount_cents\":1500,\"invoice_id\":\"$INVOICE\",\"reason_code\":\"outage\"}"
```

Scenarios: `area_outage`, `evening_disconnects`, `near_credit_limit`, `billing_question`, and, for the agent evaluation, `past_outage`, `booked_visit`, `injected_name` and `injected_invoice`. Only the first four are picked when a demo session names no scenario (`random_choice` in the listing). A credit names the invoice of the billing period it compensates, or no `invoice_id` for the current period, which is not invoiced yet. A scenario always produces the same data relative to the time it is provisioned. `POST /v1/admin/reset` deletes every sandbox (the plan catalogue stays); it exists only when `BACKOFFICE_ADMIN_RESET_ENABLED=true`, otherwise it returns 404. Sandboxes are not deleted automatically yet (M10).

### Fault injection locally

Start the backoffice with fault injection on (Compose Redis must be running); values set on the command line override `.env`:

```sh
BACKOFFICE_FAULT_INJECTION_ENABLED=true BACKOFFICE_REDIS_URL=redis://127.0.0.1:6379/1 \
  uv run uvicorn --factory northwind_backoffice.main:create_app --port 8001
curl -s -X PUT http://127.0.0.1:8001/v1/admin/faults/lost-credit -H "Authorization: Bearer $ADMIN" \
  -H 'Content-Type: application/json' -d '{"target":"credits.issue","mode":"commit_then_fail","count":1}'
curl -s http://127.0.0.1:8001/v1/admin/faults -H "Authorization: Bearer $ADMIN"            # rules and counters
curl -s -X DELETE http://127.0.0.1:8001/v1/admin/faults -H "Authorization: Bearer $ADMIN"  # remove all
```

Modes are `latency` (needs `latency_ms`), `error`, `hang` and `commit_then_fail`; each rule has either `count` (the next N matching requests) or `rate` (0-1, with an optional `seed`). `error` and `commit_then_fail` take an optional `retry_after_seconds`, sent as `Retry-After`. Rules persist in Redis until removed, including across restarts. Without the switch the control routes return 404.

### Contract snapshot

`services/backoffice/openapi.json` is the committed API contract; a test fails when the code's schema differs. After an intended contract change, regenerate and commit it with the change:

```sh
uv run northwind-backoffice export-openapi
```

## Worker, limits and observability

```sh
uv run northwind-worker run                          # outbox relay, consumers, expiry, sweeper, retention
uv run northwind-api spending status                 # or pause / resume: the kill switch
uv run northwind-backoffice purge-idempotency-keys   # also hourly in the backoffice
docker compose --profile observability up -d         # collector, Tempo, Prometheus, Grafana
OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 uv run uvicorn --factory northwind_api.main:create_app
```

Grafana: http://127.0.0.1:3001 (dashboards in the folder Northwind; traces in Explore, data source Tempo). Prometheus: http://127.0.0.1:9090 (`/alerts`). Dashboards and alert rules are files in `deploy/observability/`. Limits and worker settings: `.env.example`. Design: [architecture.md](architecture.md), [ADR 0008](adr/0008-observability-and-reliability.md).

## Voice

Needs Compose, the API with a real model (or scripted, see below), the backoffice, and in `.env` the LiveKit key pair (`LIVEKIT_API_KEY`, `LIVEKIT_API_SECRET`, 32+ characters) and `OPENAI_API_KEY` for speech. Speech is paid: `gpt-transcribe` per minute of customer audio and `gpt-4o-mini-tts` per audio token.

```sh
docker compose --profile voice up -d                 # the LiveKit server on 127.0.0.1:7880-7882
uv run northwind-voice download-files                # once: the Silero VAD model
uv run northwind-voice start                         # the worker; `dev` reloads on changes
CORS_ALLOWED_ORIGINS='["http://localhost:3000"]' uv run uvicorn --factory northwind_api.main:create_app
```

Then, with the frontend running, start a chat at http://localhost:3000 and click "Talk to us". The browser asks for the microphone. Headphones keep the agent's voice out of the microphone. End the call with End call; the spoken turns are in the thread and, for a booking or credit, in the request's detail in the console.

Without the three `LIVEKIT_` values, `POST .../voice-calls` answers 503 and the rest of the API works as before. `VOICE_SPEECH_PROVIDER=scripted` makes no speech calls (tests). Settings: `.env.example`, section voice worker. Design: [architecture.md](architecture.md#voice), [ADR 0009](adr/0009-voice-channel.md).

**Voice latency measurement** (PAID: model and speech, about $0.13 per call on 2026-11-22). With the API, worker (logging JSON to a file), LiveKit and backoffice running, a scripted customer plays the committed utterances in `evals/voice/utterances/` into a real call:

```sh
LOG_FORMAT=json uv run northwind-voice start > worker.log 2>&1 &
uv run python evals/voice/measure.py --worker-log worker.log --out results/voice-latency/<stamp>_call_<commit>
```

`--turns N` plays only the first N turns. The utterances were made once with `evals/voice/make_utterances.py` (paid, about $0.002); regenerating them changes the measurement's input. Results: `results/voice-latency/README.md`.

## Knowledge base

Support documents live in `knowledge_base/`, one Markdown file per document with YAML front matter. `knowledge_base/README.md` describes the format, how the corpus was written and the deliberately difficult content.

After adding or changing a document, check it:

```sh
uv run northwind-knowledge validate
```

The command checks front matter and structure, then compares every stated fact (plan prices and speeds, credit limits, booking rules, device names, serial formats) with the backoffice plan catalogue (`northwind_backoffice.catalogue`), the backoffice settings defaults and scenario constants, and the agent policy (`agent_core.policy`). It opens no connection and calls no API. The same check runs as a unit test.

### Ingestion

Ingestion loads the documents into the knowledge tables of the API database (`DATABASE_URL`; run `uv run alembic upgrade head` first). It is incremental: only chunk texts without an embedding for the chosen model are sent to the embedding API, so re-running on an unchanged knowledge base costs nothing.

| Task | Command |
|---|---|
| See what a real run would embed (no writes, no calls, no key needed) | `uv run northwind-knowledge ingest --dry-run` |
| Ingest offline with fake embeddings (for trying things out) | `uv run northwind-knowledge ingest --provider fake` |
| Ingest with OpenAI, the retrieval default (`text-embedding-3-large` at 1536 dimensions) | `uv run northwind-knowledge ingest` |
| Another model, size or chunking profile | add `--model text-embedding-3-small` (a model alone means its full size), `--dimensions 512`, `--profile sections-2000-plain` |

### Searching

```sh
uv run northwind-knowledge search "my internet drops every evening"
```

prints the top results of keyword, vector and hybrid search, one method after another (`-k` sets how many, `--include-superseded` adds superseded documents). Vector and hybrid search embed the query, a single small OpenAI call. To experiment offline, ingest with `--provider fake` and search with `--provider fake`; fake embeddings only reflect shared words, so the vector results are not meaningful then.

### Evaluating retrieval

```sh
uv run northwind-knowledge eval --split dev --config keyword --config vector --config hybrid
```

runs the presets over the development questions and writes a dated folder under `results/retrieval/`. Commit first (or pass `--allow-dirty`, which is recorded). Question set, metrics, presets, the held-out rules and the output files are described in [evaluation.md](evaluation.md). `--provider fake` with `--results-dir` outside the repository runs everything offline, for trying the runner; such results are not meaningful and are not committed.

**Cost.** Only real ingestion, searches and evaluation runs call OpenAI, and only they need `OPENAI_API_KEY`. Tests and CI never call it: they use a deterministic fake provider, and the test fixtures blank the key. Each real run prints the token count the API reported; record it with the run. Run `--dry-run` first to see how many inputs and characters would be sent.

## Database migrations

The schema is created and changed only by Alembic migrations in `services/api/migrations/versions/`, never by hand. A migration is a versioned script that moves the schema from one revision to the next (and back), so every database, local, CI or cloud, reaches the same schema by running the same scripts in order. Alembic records the applied revision in the `alembic_version` table. The Alembic configuration is `[tool.alembic]` in the root `pyproject.toml`; the connection comes from `DATABASE_URL`. The chain also covers the knowledge tables: `env.py` compares against both the API models and `northwind_knowledge.models`.

| Task | Command |
|---|---|
| Apply all migrations | `uv run alembic upgrade head` |
| Show the current revision | `uv run alembic current` |
| Roll back everything | `uv run alembic downgrade base` |
| Check that models and migrations match | `uv run alembic check` |
| Create or migrate the agent's checkpoint tables | `uv run northwind-api setup-checkpoints` (after `upgrade head`; safe to repeat) |
| Draft a new migration from model changes | `uv run alembic revision --autogenerate --rev-id 0002 -m "<what changes>"` |

The agent's checkpoint tables are the exception to Alembic: LangGraph's checkpointer creates and migrates them itself, in the schema `agent_checkpoints`, which Alembic does not manage (see architecture, "Checkpointer and durability").

Autogenerate only drafts: always read and edit the generated file before committing it. It does not detect everything; for example, it does not compare CHECK constraints, and it does not create extensions. Revision IDs are sequential (`0001`, `0002`, ...). The test suite checks that the models match the migrated schema, and that the migrations upgrade, downgrade to base and upgrade again on an empty database.

## Tests

| Tests | Needs | Command |
|---|---|---|
| All | Compose running, `TEST_DATABASE_URL`, `REDIS_URL`, `BACKOFFICE_TEST_DATABASE_URL`, `BACKOFFICE_TEST_REDIS_URL`, `KNOWLEDGE_TEST_DATABASE_URL`, `API_BACKOFFICE_TEST_DATABASE_URL`, `AGENT_BACKOFFICE_TEST_DATABASE_URL` and `AGENT_TEST_DATABASE_URL` in `.env` | `uv run pytest` |
| Unit only | Nothing | `uv run pytest -m "not integration"` |

Integration tests (marker `integration`) run against a real Postgres and Redis, never SQLite: SQLite differs from Postgres exactly where these tests matter (constraints, concurrency, types). At the start of each run, the test setup drops and recreates the database named in `TEST_DATABASE_URL` on the local Postgres, so the name must end in `_test`; the setup refuses any other name. If `TEST_DATABASE_URL` or `REDIS_URL` is missing, integration tests fail instead of being skipped, so a misconfigured CI job cannot pass silently.

The test setup migrates the test database to the latest revision once per run. Before each integration test that uses the database, all tables are truncated, so every test starts empty. Truncation is used instead of rolling back a transaction per test, because the concurrency tests need several real connections that commit. Migration round-trip tests use a separate scratch database (`<name>_scratch_test`), so they never disturb the shared test schema.

Each test builds its own app, connection pool and Redis client through the in-process HTTP client (`httpx.ASGITransport`), so no state is shared between tests through the app.

The knowledge integration tests use `KNOWLEDGE_TEST_DATABASE_URL`, recreated at the start of each run and migrated with the API's migrations, because the knowledge tables are part of the API schema. Their fixtures are in `packages/knowledge/tests/integration/conftest.py`.

The backoffice tests have their own fixtures (`services/backoffice/tests/conftest.py`) and their own test database, `BACKOFFICE_TEST_DATABASE_URL`, recreated at the start of each run in the same way. They generate fresh service tokens for every run, so no token value is stored in any file, locally or in CI. Fault-injection tests use `BACKOFFICE_TEST_REDIS_URL` (a Redis database of their own) and delete only `backoffice:faults:*` keys.

The API and agent_core integration tests run a real backoffice app in the test process (`httpx.ASGITransport`), so demo sessions and the agent's backoffice client meet real sandboxes, business rules and idempotency. Each uses its own backoffice database, `API_BACKOFFICE_TEST_DATABASE_URL` and `AGENT_BACKOFFICE_TEST_DATABASE_URL`, because every member's setup drops and recreates its databases in the same run; sharing one would pull it from under another member's tests. The names must end in `_test`, like the others. The agent_core tests also use `AGENT_TEST_DATABASE_URL`: the API schema with the whole knowledge base ingested using fake embeddings, so `search_knowledge` runs against real chunks without calling OpenAI, and the agent's checkpoint schema (`agent_checkpoints`).

Agent tests never call a model: `agent_core.testing.ScriptedChatModel` plays one from a script, streamed in small chunks like a real provider. The crash-and-resume test also starts a child process (`packages/agent_core/tests/agent_integration/crash_process.py`) that ends itself in the middle of a backoffice request, to prove a write survives a killed process. The API's takeover test does the same with a whole API app (`services/api/tests/integration/turn_crash_process.py`) and takes the turn over through the events endpoint.

## Frontend

Needs Node 24 (`frontend/.nvmrc`) and pnpm 11 (the version is pinned in `frontend/package.json`). From `frontend/`:

```sh
pnpm install --frozen-lockfile
cp .env.example .env.local        # NEXT_PUBLIC_API_URL, the API's base URL
pnpm dev                           # http://localhost:3000, with the API running
pnpm lint
pnpm typecheck                     # next typegen && tsc --noEmit
pnpm test                          # Vitest: SSE parser, reconnects, chat state, components, voice, console
pnpm build
pnpm e2e                           # Playwright, see below
```

The API must allow the frontend's origin: `CORS_ALLOWED_ORIGINS=["http://localhost:3000"]`.

`frontend/pnpm-workspace.yaml` sets pnpm's supply-chain checks: versions must be a week old (`minimumReleaseAge`), transitive dependencies come from the registry only, and versions younger than 30 days must not have weaker publishing trust than earlier ones. An install that fails one of these names the package; do not lower the settings to get past it without reviewing that package.

### End-to-end test

`pnpm e2e` drives the installed Google Chrome against the local stack in scripted demo mode, on two projects: `desktop` and `mobile` (390x844, touch). The flows: landing page to a streamed reply with tool activity, a citation and a readable excerpt; a $25 credit confirmed, approved in the operator console in a second browser and shown as done without a reload, then operator sign-out; a technician visit booked with readable times; a reload in the middle of a reply; a refused microphone, an ended session and a missing page; and, on the desktop, the credit flow and a rejection with the keyboard alone. `e2e/checks.ts` fails a main screen on a serious or critical axe violation, on horizontal scrolling and, on the touch project, on a control smaller than 44 by 44 pixels. Voice itself is not covered: it needs LiveKit and paid speech.

It creates or resets its own operator, `e2e-operator@northwind.test`, with a new random password on each run (`create-operator --replace-password`, reading `DATABASE_URL` from `.env`); it never uses your operator account. Playwright starts the backoffice, the API (with `AGENT_SCRIPTED_DEMO=true` and `RATE_LIMITS_ENABLED=false`, because the tests start more demo sessions than one visitor may) and the production frontend, or reuses ones already running, and refuses to run if the API is not in demo mode. An API you started yourself keeps its own limits, so set `RATE_LIMITS_ENABLED=false` on it too. It needs Compose, both databases migrated, `setup-checkpoints` and an ingested knowledge base. `SCREENSHOTS=1 pnpm e2e` also writes the README screenshots in `docs/screenshots/` (desktop project). Without Chrome: `pnpm exec playwright install chromium` (a download of about 150 MB) and `PLAYWRIGHT_CHANNEL=chromium`.

Against the local cluster (`E2E_TARGET=cluster`) only the two tests tagged `@cluster` run, on the desktop, because the cluster keeps its rate limits.

It runs locally only, not in CI: CI would need a browser download, knowledge ingestion and three servers per run, a few minutes and a new source of flaky failures. CI covers the same contract with the backend streaming tests and the frontend's fixture tests.

## Workspace layout

The repository is a uv workspace: several Python packages in one repository, sharing one lockfile (`uv.lock`) and one virtual environment (`.venv`). Each member uses a `src/` layout, so tests import the installed package, not files from the working directory.

| Member | Path | Import name |
|---|---|---|
| `northwind-agent-core` | `packages/agent_core` | `agent_core` |
| `northwind-knowledge` | `packages/knowledge` | `northwind_knowledge` |
| `northwind-api` | `services/api` | `northwind_api` |
| `northwind-backoffice` | `services/backoffice` | `northwind_backoffice` |
| `northwind-observability` | `packages/observability` | `northwind_observability` |
| `northwind-worker` | `services/worker` | `northwind_worker` |
| `northwind-voice` | `services/voice` | `northwind_voice` |

Dev tools live in the root `dev` dependency group, never in a member's runtime dependencies. To add a runtime dependency to a member: `uv add --package northwind-api <name>`. Commit `uv.lock` with the change.

## Checks

| Check | Command |
|---|---|
| Lint | `uv run ruff check .` |
| Format (check only) | `uv run ruff format --check .` |
| Format (apply) | `uv run ruff format .` |
| Type check (strict, all members) | `uv run mypy` |
| Tests | `uv run pytest` |
| All pre-commit hooks on all tracked files | `uv run pre-commit run --all-files` |

The ruff rule families are selected and explained in `pyproject.toml` (`[tool.ruff.lint]`).

### Git hooks

- `.githooks/pre-commit` runs the pre-commit framework (`.pre-commit-config.yaml`) on staged files: ruff, mypy, the frontend's eslint (staged files) and `pnpm typecheck` (whole project, when a TypeScript file is staged), file hygiene, private-key detection and gitleaks secret scanning. The frontend hooks need `pnpm install` in `frontend/`; CI's Python job skips them (`SKIP=`) because the frontend job runs the same checks. The framework's own `pre-commit install` is not used because it refuses to work when `core.hooksPath` is set.
- `.githooks/commit-msg` rejects commit messages with AI attribution. CI runs the same script on every pushed commit through `scripts/check-commit-messages.sh`.

Test the hooks without committing:

```sh
.githooks/pre-commit; echo $?
.githooks/commit-msg <message-file>; echo $?
scripts/check-commit-messages.sh "" HEAD   # every commit reachable from HEAD
```

The first pre-commit run downloads the hook environments, including a Go toolchain to build gitleaks, so it takes a few minutes. Later runs reuse the cache in `~/.cache/pre-commit`.

`pre-commit run --all-files` covers tracked files only; new files are checked once staged.

## Local infrastructure

`compose.yaml` runs Postgres 18 with pgvector (`pgvector/pgvector:0.8.7-pg18-trixie`) and Redis 8 (`redis:8.10.3`), and, with the profile `observability`, the observability stack; with the profile `voice`, the LiveKit server. Both are bound to `127.0.0.1` only, so nothing is reachable from other machines on the network. Credentials and ports come from `.env`.

The host ports default to 5432 (Postgres) and 6379 (Redis). If either is already taken on your machine, set `POSTGRES_PORT` or `REDIS_PORT` in `.env` to a free port (for example `POSTGRES_PORT=55432`) and run `docker compose up -d` again. Inside the containers the ports stay 5432 and 6379; only the host side changes, so host tools must use the port from `.env`.

| Task | Command |
|---|---|
| Start | `docker compose up -d` |
| Status and health | `docker compose ps` |
| Logs | `docker compose logs -f postgres` (or `redis`) |
| Postgres shell | `docker compose exec postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` |
| Redis shell | `docker compose exec redis redis-cli` |
| Stop (keep data) | `docker compose down` |
| Reset all local data | `docker compose down -v` (deletes the named volumes) |

The `vector` extension is installed in the image but not created; a migration creates it (milestone 2).

**Postgres compatibility.** Local development runs Postgres 18, but schema and queries must stay compatible with Postgres 17. Avoid PG18-only features such as the built-in `uuidv7()`: the cloud plan's Neon version is confirmed only when an account exists (ADR 0010).

## Local Kubernetes

The whole system in a k3d cluster: [deployment.md](deployment.md) (setup) and [operations.md](operations.md) (runbook). Stop Compose first; the cluster has its own Postgres and Redis.

| Task | Command |
|---|---|
| Create the cluster (once) | `deploy/k8s/cluster.sh up` |
| Build and load the images | `deploy/k8s/cluster.sh images` (clean working tree; tag = commit) |
| Deploy another commit's images | `IMAGE_TAG=<commit> deploy/k8s/deploy.sh [overlay]` |
| Deploy | `deploy/k8s/deploy.sh` (or `deploy/k8s/deploy.sh local-loadtest`) |
| Check the network policies | `deploy/k8s/check-network-policies.sh` |
| Render an overlay | `kubectl kustomize deploy/k8s/overlays/<overlay>` |
| End-to-end test against the cluster | in `frontend/`: `E2E_TARGET=cluster pnpm e2e` |
| Delete the cluster | `deploy/k8s/cluster.sh down` |

The tests of `deploy/k8s/create_secrets.py` run with the normal suite (`deploy/k8s/tests`).

## Load test and game days

Both need the cluster on the `local-loadtest` overlay and run in scripted demo mode ($0). Install the load-test tools once with `uv sync --group load`.

| Task | Command |
|---|---|
| Load test | `evals/load/run.sh <name> [stages] [seconds per stage]` (default stages 5,10,20,40,80 customers, 180 s each; rules in `evals/load/criteria.md`); writes `results/load/<name>/` |
| Report of a run | `uv run python evals/load/report.py results/load/<name>` |
| Backoffice faults | `evals/gameday/faults.sh set <name> '<json>'`, `list`, `clear` (the admin token stays in the pod) |
| Integrity check (every side effect exactly once) | `uv run python evals/gameday/check_integrity.py --since <ISO time> [--out <file>]` |
| Game day 1, 2, 3 | `evals/gameday/pod-loss.sh <name> [sigkill\|delete]`, `evals/gameday/dependency-failure.sh <name>`, `evals/gameday/rolling-update.sh <name>` |
| Dashboard screenshots of a window | in `frontend/`: `node scripts/grafana-screenshots.mjs <out dir> <from ISO> <to ISO>` |

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests. Job `checks`: `uv sync --locked`, all pre-commit hooks, pytest (unit and integration), a gitleaks scan of the full Git history, and the commit-message check over the pushed or pull-request commits. Job `frontend`: `pnpm install --frozen-lockfile`, lint, type check, tests and the production build. Job `images` (milestone F): builds the five images, scans each with Trivy (fails on a HIGH or CRITICAL vulnerability with a fix available) and checks the Dockerfiles' configuration. Job `manifests`: builds the `local` and `cloud` overlays with kustomize, validates them with kubeconform (strict) and runs Trivy's Kubernetes configuration checks.

Integration tests in CI use Postgres and Redis service containers with the same images and tags as `compose.yaml`. The CI Postgres uses trust authentication (no password): it exists only for the job and is reachable only from the runner, and this keeps any password out of the workflow file.

### Upgrading gitleaks

The gitleaks version appears in two places: `rev` in `.pre-commit-config.yaml` (local hook) and `GITLEAKS_VERSION` in `.github/workflows/ci.yml` (history scan). Change both together. At the same time, replace `GITLEAKS_SHA256` in the workflow with the `linux_x64.tar.gz` entry from the `gitleaks_<version>_checksums.txt` file on the official release page (github.com/gitleaks/gitleaks/releases), then run `uv run pre-commit run --all-files`.
