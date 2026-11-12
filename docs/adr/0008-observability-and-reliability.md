# ADR 0008: Observability and reliability

- Status: Accepted
- Date: 2026-11-12
- Decisions: 6 (observability), 9 (fallback model), 19 (Langfuse) in [implementation-plan.md](../implementation-plan.md); builds on [ADR 0002](0002-backoffice-boundary-and-idempotency-contract.md) (idempotency, no 4xx retries) and [ADR 0005](0005-streaming-and-turn-leases.md) (leases)
- Evidence: tests named below; `results/slo/README.md`; `results/milestone-d/2026-11-12-live-verification.md`; screenshots `docs/screenshots/observability-*.png`

## Context

Until milestone D the system logged plain text and nothing else: no traces, no metrics, no record of cost at runtime. A fallback could happen unseen. That was not hypothetical: in milestone B the redis-py 5-second socket timeout made every stream reader fall back to Postgres, and nothing showed it until a live check. The agent also had no deadline below the turn, retried the model once whatever the error, could not tell a transient backoffice failure from a refusal, and had no rate limits, no spending cap, no background worker, and no cleanup of anything.

## Decisions

**Telemetry: OpenTelemetry, one shared package.** `packages/observability` sets up one tracer and meter provider per process (OTLP/HTTP when `OTEL_EXPORTER_OTLP_ENDPOINT` is set, otherwise recorded and dropped), redacted JSON logs with trace IDs, and every metric in one module, so names and labels stay consistent and a test checks that dashboards and alerts refer only to metrics that exist. agent_core records through the OpenTelemetry API only. FastAPI 0.162's built-in OpenTelemetry support makes the server spans and HTTP metrics (the planned contrib FastAPI instrumentation was not needed); httpx transports are instrumented one by one, so only calls between our own services carry trace headers, never calls to model providers; psycopg is instrumented for every connection. Spans and logs never carry message text, tool arguments or tokens.

**One trace per customer turn.** The request span is the root; the turn's task inherits it; the nodes, model calls (GenAI attributes: tokens, cached tokens, cost), tool calls, retrieval, backoffice calls, the backoffice's own spans and the database calls sit below. The turn row stores its trace context, so a takeover in another process joins the same trace (linking the request that took over), and the outbox row stores it, so the worker's handling of an event joins the trace of the change.

**Local stack, opt-in.** Compose profile `observability`: OpenTelemetry Collector, Tempo, Prometheus (alert rules from files), Grafana (dashboards and data sources from files, anonymous on loopback). The collector is the only thing the services know, so milestone F changes one file to send telemetry elsewhere.

**Every fallback is counted.** One counter, `degraded.events{mode}`, for every fallback and degraded mode, with one dashboard panel and one alert (`DegradedModeActive`).

**Retries at one layer, never on a refusal.** The backoffice client retries timeouts, connection errors and 502/503/504 (and 429 when the server sends Retry-After) at most twice, with full-jitter exponential backoff or the server's Retry-After; writes are resent with the same idempotency key. A 4xx is never retried (ADR 0002). SDK retries are off. Each call's timeout is the smaller of its own and what the turn has left (a context-variable deadline set by the turn).

**Circuit breakers** for the backoffice, each model and embeddings: open after 5 consecutive transient failures, fail fast for 30 seconds, one probe. Per process; configured defaults, not measurements.

**Degraded modes.** Embeddings unavailable: keyword retrieval. Backoffice unavailable: the tool result says so (already retried, do not try again) and the graph records a handoff in code, so the reply is honest and someone follows up whatever the model does.

**Fallback model: built, disabled.** A router sends a call to a second provider's model on a transient failure or an open breaker, only before any reply text was sent, with the history reduced to text and tool calls. A fallback answers customers with the same tools, so the API refuses any model not in `SAFETY_APPROVED_FALLBACKS`, which names the safety run each entry passed. The author chose not to run the Gemini safety evaluation in milestone D (2026-11-12): the list is empty and the fallback is disabled.

**Limits.** Redis token buckets (one Lua script, Redis's clock) for demo sessions per IP and messages per session, 429 with Retry-After; token budgets per session and per IP per day; a daily spending kill switch checked before every model call. Rate limits and budgets fail open (counted, alerted); the kill switch fails closed, so cost stays bounded when Redis is down.

**Worker: transactional outbox and Redis Streams.** Events are written in the same transaction as the change; a relay publishes them (marking a row only after XADD); consumer groups deliver at least once; each consumer's effect and its `processed_events` row commit together, so redelivery acts once; entries of a dead consumer are reclaimed; after 5 deliveries an entry goes to a dead-letter stream; a reconciler republishes what Redis lost. The worker builds the API's own resources, so its sweeper runs turns under the same leases.

**Retention.** Sessions one day after expiry; demo users 7 days after their last session: deleted entirely without action requests; with requests, the user, requests and append-only audit trail stay and the conversation is removed (message text, case summaries, the model's credit note, checkpoints, buffers, the sandbox). The backoffice purges its own idempotency keys after 7 days.

**Langfuse: deferred** (decision 19). The spans already carry model, tokens and cost per call. Langfuse would add prompt and evaluation views; self-hosting v3 needs Postgres, ClickHouse, Redis and object storage, and the cloud option sends conversation content to a third party. Revisit with real traffic and a calibrated judge.

**The scripted model is not billed.** Calls answered by the scripted model (tests, demo mode) are recorded in traces and metrics with provider `scripted` and `northwind.billable=false`, and charge nothing to token budgets or spending, so demo traffic cannot use up a customer's budget or stop real turns through the kill switch (author's decision, 2026-11-12). It is judged by the model that answered, because demo mode runs the scripted model under the configured model's name; the checks before each call still apply, since the model is not known until it answers.

**Refused is not failed.** A turn that a token budget or the kill switch stops while it runs ends with the limit reply and the outcome `refused`, kept out of the success SLO and the failed-turns panel, so their alerts mean something broke (found when checking the fault-injection run, `results/milestone-d/2026-11-12-live-verification.md` section 7).

**SLOs, from a measurement.** Rule committed first (`evals/slo/criteria.md`), then 20 real-model turns: 99% turn success and 95% of turns showing reply text within 52 seconds, over 7 days, with multi-window burn-rate alerts. Provisional until the milestone F load test.

## Evidence

Mutation checks (2026-11-12), each restored afterwards:

| Protection broken on purpose | Tests that fail |
|---|---|
| The backoffice client retries 4xx | 18 |
| The kill switch lets calls through when Redis fails | 1 (the Redis-down test) |
| Token buckets always allow | 3 |
| The relay marks an event published before XADD | 1 (the failed-publish test) |
| The fallback guard accepts any model | 1 |

Fault injection end to end (`services/api/tests/integration/test_api_fault_injection.py`): a transient error retried and invisible; latency below the timeout without a retry; a hang cut off and retried; an outage answered honestly with a handoff per turn, then failing fast with the breaker open; commit-then-fail on a confirmed credit through the agent giving exactly one credit. Model fallback (`test_agent_core_router.py`, `test_api_model_fallback.py`), keyword fallback (`test_agent_core_retrieval_degraded.py`), limits (`test_api_limits.py`), worker (`services/worker/tests`), retention (`test_api_retention.py`).

Live, 2026-11-12: one real-model turn as one trace across two services, 72 spans, with tokens and cost on its two model calls; a fault-injection run on the dashboards (30% errors, a full outage with the breaker open, recovery); commit-then-fail through an operator's approval, one $25 credit; 429 with Retry-After; the kill switch refusing with Redis stopped; an event surviving a worker restart, delivered once; both retention paths.

## Consequences

- An incident starts from the reliability dashboard (degraded events, breaker state, retries, outbox age) and goes to a trace through a histogram's exemplar or a log line's trace ID.
- Breaker state and rate-limit buckets are per process and per Redis: with several API replicas, breakers open independently. Acceptable until milestone F's replicas.
- The first SLO target (52 s to first reply text) reflects one day's provider latency, about 11.5 seconds per model call; it is close to the 60-second turn deadline and is revisited with the load test.
- The fallback provider is code and tests only until a safety run passes.
- Limits on open event streams per session (ADR 0005) are not built.
