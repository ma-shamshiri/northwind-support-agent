# Architecture

What exists now, how a request moves through it, and what is planned. The target design and the reasons behind it are in [implementation-plan.md](implementation-plan.md); this document describes the code as built.

## Components

| Component | Status | Role |
|---|---|---|
| `services/api` | Exists (M2) | FastAPI service. Health and readiness endpoints. |
| PostgreSQL 18 + pgvector | Exists (local Compose, CI service) | Durable record: users, sessions, threads, messages. |
| Redis 8 | Exists (local Compose, CI service) | Checked for readiness; no data stored yet. |
| `packages/agent_core` | Skeleton | Agent graph (M5). |
| `services/backoffice` | Planned (M3) | Simulated business systems. |
| `services/worker` | Planned (M4, M10) | Ingestion, outbox, online evaluation. |
| `services/voice` | Planned (M11) | LiveKit Agents worker. |
| `frontend` | Planned (M6) | Next.js customer view and operator console. |

## API service

`northwind_api.main.create_app` builds the app. Its lifespan creates one SQLAlchemy async engine (connection pool, psycopg 3 driver) and one Redis client at startup, shares them through `app.state`, and closes them at shutdown. Configuration is `northwind_api.config.Settings`, read from the environment and `.env` and validated before the app starts. Secrets are `SecretStr` and never appear in reprs, logs or validation errors.

Every error response has one shape, produced by the handlers in `northwind_api.errors`:

```json
{"error": {"code": "not_found", "message": "Not Found", "details": null}}
```

`details` is set only for validation errors, and lists the location, message and type of each problem without echoing the submitted value. Unhandled exceptions return a generic 500 and log the exception type, method and path; request headers and query strings are not logged. The engine uses `hide_parameters=True`, so SQL error messages do not contain bound values.

## Health versus readiness

| Endpoint | Question | Checks | Fails when |
|---|---|---|---|
| `GET /healthz` (liveness) | Is the process working? | Nothing beyond responding | The process is stuck or dead |
| `GET /readyz` (readiness) | Should this instance receive traffic now? | Postgres (`SELECT 1`) and Redis (`PING`), concurrently, each bounded by `READINESS_TIMEOUT_SECONDS` | Either dependency fails or is too slow (503) |

Kubernetes (M12) restarts a pod whose liveness probe fails, and stops sending traffic to a pod whose readiness probe fails. Liveness must not check dependencies. If it checked Postgres, a database outage would make every API pod fail liveness at once; Kubernetes would restart them all, repeatedly, which cannot fix the database, drops in-flight requests and delays recovery when the database returns. With dependencies only in readiness, the pods stay up, stop receiving traffic while Postgres is down, and become ready again as soon as it returns.

A failing readiness response keeps the readiness shape (`{"status": "not_ready", "checks": {...}}`) rather than the error envelope, because probes read only the status code and an operator needs to see which dependency failed. Failure details are logged, not returned.

## Database

The schema is owned by Alembic migrations (`services/api/migrations`); the ORM models in `northwind_api.models` mirror it, and a test fails if they drift apart. Migration `0001` enables the `vector` extension (unused until M4) and creates:

| Table | Holds | Key constraints |
|---|---|---|
| `users` | Demo customers and operators | Role is `demo_customer` or `operator`. Operators have an email and password hash; demo customers have neither. Emails are lowercase and unique. |
| `sessions` | Login sessions | Stores only the 32-byte SHA-256 hash of the bearer token, unique. Expiry and revocation timestamps. |
| `threads` | Conversations, each owned by one user | Title at most 200 characters. Indexed by owner and last update. |
| `messages` | Messages in a thread | `(thread_id, client_message_id)` unique, for idempotent retries. A customer message must have a `client_message_id`; assistant messages (M5) have none. Content must not be empty. |

Conventions: UUID primary keys generated in Python; `timestamptz` columns defaulting to the database clock; enumerations stored as strings with CHECK constraints (not native Postgres ENUM types, which are harder to change in migrations); deterministic constraint names. Deleting a user deletes their sessions, threads and messages. The schema stays compatible with Postgres 17 (decision 25).
