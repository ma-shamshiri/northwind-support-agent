# Milestone D live verification, 2026-11-12

Local Compose with the `observability` profile (collector, Tempo, Prometheus, Grafana),
the backoffice, the API and the worker running on the host, all exporting OTLP to
`http://127.0.0.1:4318`. Times are UTC.

## 1. One customer turn as one trace (real model)

From the SLO run (`results/slo/README.md`, `gpt-6.1-sol`): trace
`5a9f96f65f26213da97f4592243f1349`, read from Tempo through Grafana's data source proxy
(`/api/traces/<id>`) and shown in `docs/screenshots/observability-trace.png`.

- 2 services (`northwind-api`, `northwind-backoffice`), 72 spans, one trace ID, 20.52 s.
- Under `POST /v1/threads/{thread_id}/messages`: `agent.turn`, `node prepare`,
  `node agent` (2), `node policy_gate`, `node tools`, `node finalize`, `chat gpt-6.1-sol`
  (2), `execute_tool list_appointments`, the backoffice's server spans and SQL spans in
  both services (41 in the API, 7 in the backoffice).
- The two model spans: 3,466 input (3,244 cached) and 15 output tokens, $0.000918; 3,574
  input (3,340 cached) and 54 output tokens, $0.001342.

## 2. Fault injection on the dashboards (scripted demo mode, no cost)

Backoffice with `BACKOFFICE_FAULT_INJECTION_ENABLED=true`; API in scripted demo mode with
`LIMITS_KEY_PREFIX=demo-faults` and a demo-session burst of 50 (later 500, see below).
Traffic: evening-disconnect conversations, one message a second. Phases set through
`PUT /v1/admin/faults/<name>`, 15:10 to 15:24:

1. Baseline, 90 s.
2. `target="*"`, error 503, `rate=0.3`, 120 s: retries.
3. `target="*"`, error 503, `rate=1.0`, 90 s: outage.
4. Cleared; latency 400 ms on every route; recovery.

The demo-session rate limit (burst 50, 6 per hour) stopped the traffic script after
phase 3 with a 429; the API was restarted with a burst of 500 and a new key prefix, and
the run continued from phase 4. The reliability dashboard over that window
(`docs/screenshots/observability-reliability.png`): 70 injected faults, 30 retries
(backoffice, 5xx), the backoffice breaker reaching 2 (open) during the outage and 17 calls
refused by it, 20 degraded events (`backoffice_unavailable`, one per turn that met the
outage), 19 unavailable tool results.

**Found and fixed:** 49 turns failed with the apology during the outage. The cause was the
scripted demo model, not the agent: its scripts read tool data as if every call worked
and raised `KeyError` on an `unavailable` result (54 in the API log). The demo now answers
that the account systems are unreachable and that the case was recorded
(`6ada13f`, test in `test_api_demo_mode.py`). The handoffs were recorded by code in every
case. After the restart, the breaker gauge kept showing 1 (half-open) for one instance:
the stopped first API process, whose last value the collector keeps for up to 10 minutes.

## 3. Commit-then-fail through the agent

Scripted demo, `evening_disconnects`: "Can I get a credit for the drops?" (a $25 proposal,
above the $10 limit), "yes" (waits for an operator); then a rule
`target="credits.issue" mode="commit_then_fail" status_code=503 count=1` and the operator's
approval through `POST /v1/operator/action-requests/{id}/decision`.

- The fault fired once: the credit committed, the response was lost.
- The action turn's client retried with the same key; the backoffice replayed it.
- The account has one credit: `[2500]` cents. The request is `executed`; the outbox holds
  `approved` and `executed`; the worker delivered both notifications.

## 4. Rate limit and kill switch

- 7 messages in a row on one session: 6 × 201, then 429 `rate_limited` with `Retry-After: 3`.
- `docker compose stop redis`, then a message: 503 `spending_paused` (the kill switch fails
  closed); `/readyz` 503 with `redis: unavailable`; the log has one
  "kill switch: spending counter unavailable" and one rate limit let through.
  `docker compose start redis`: ready again.

## 5. The outbox across a worker restart, and cleanup

- Worker stopped; a proposal expired with `uv run northwind-api expire-action-requests`:
  outbox event 3 (`expired`), unpublished. Worker started: published once
  (`publish_count` 1), processed once, one notification delivery.
- Two demo users aged (created 10 days ago, sessions expired 8 days ago), then the
  retention job run once (`with_lock(..., "retention", apply_retention)`): the user
  without action requests was deleted; the user with one kept the user row, request and
  audit trail, `content_removed_at` set, every message reading
  "[Removed after the retention period.]". Afterwards no orphaned sandbox was left; how
  many the run removed was not captured (the one-off process exported no metrics).

## 6. The fallback provider

Not evaluated: the author decided on 2026-11-12 to skip the Gemini safety run. The
fallback stays disabled (`SAFETY_APPROVED_FALLBACKS` is empty).

## 7. The "Failed turns" panel, rechecked (after the milestone commit)

The reliability dashboard showed 48-49 failed turns for the fault-injection window. From
the database (`agent_turns`, 15:00 to 15:40 UTC), the turns of that window:

| Status | Error code | Turns | What it was |
|---|---|---|---|
| completed | | 102 | Answered |
| failed | `KeyError` | 54 | The scripted demo bug during the outage (section 2), fixed in `6ada13f`. A real failure of the demo model, correctly counted as failed |
| failed | `token_budget` | 1 | 15:17: the per-IP daily token budget (500,000) ran out mid-turn, used up by the demo traffic from 127.0.0.1 (the scripted model reports tokens too). A limit doing its job, wrongly counted as failed |

The panel showed fewer than 55 because Prometheus `increase()` extrapolates, and the
first API process's series expired from the collector after its restart.

Requests refused before a turn starts (429 rate limits and budgets, 503 kill switch) never
become turns, so they were never in this count. But a turn stopped by a limit while it
ran (token budget or kill switch) was counted as `failed`, and so lowered the success SLO
although nothing broke. Fixed: such turns now have the outcome `refused`
(`TurnView.refused`, from the turn's error code); the success SLO counts only
`completed`, `failed` and `error` (unchanged expressions, now with `refused` outside
them); the "Failed turns" panel counts `failed` and `error` only; a new panel "Turns
stopped by a limit" shows `refused`. Test: `test_a_budget_that_runs_out_mid_turn_ends_it_with_the_limit_reply`
now checks the outcome is `refused` and not `failed`.
