# SLO measurement, 2026-11-12

Method and target rule: `evals/slo/criteria.md`, committed in `2f37a2e` before the run.

## Run

- Command: `uv run python evals/slo/measure.py --out results/slo/2026-11-12T145852Z_gpt-6.1-sol_2f37a2e`
- Set-up: local Compose (Postgres, Redis, observability stack), the API with
  `AGENT_SCRIPTED_DEMO=false SPEND_DAILY_LIMIT_USD=1.00 LIMITS_KEY_PREFIX=slo-2026-11-12
  OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`, the backoffice and the worker, at
  commit `2f37a2e`. Model `gpt-6.1-sol`, reasoning effort low, prompt `system_v3`.
- Time: 14:58 to 15:08 UTC. 5 sessions, one per scenario, 4 messages each.
- A dry run of the same script in scripted demo mode came first (no cost, not used).

## Results

| Indicator | Value | Source |
|---|---|---|
| Turns answered without apology | 20 / 20 | `turns.jsonl` |
| Time to first token (client), p50 / p95 / max | 20.98 s / 34.41 s / 37.28 s | `turns.jsonl`, nearest rank |
| Turn duration (client), p50 / p95 | 22.45 s / 36.91 s | `turns.jsonl`, nearest rank |
| Time to first token (API histogram), p50 | about 23.4 s | Prometheus, `histogram_quantile` over the run's window (interpolated; the buckets then ended at 30 s, so its p95 reads as 30 s) |
| Model calls | 43 counted, mean 11.54 s each | `agent_model_call_duration_seconds` over the run's window (`increase` extrapolates slightly) |
| Backoffice tool calls | 17-48 ms mean per tool | `agent_tool_duration_seconds` |
| Tokens | 138,720 input (126,174 cached), 1,677 output | `messages` rows of the 20 replies |
| Cost | $0.0545 | the replies' `cost_usd`, and the run's spending counter |

The time is in the model: about two calls before the reply text, around 11.5 s each.
The tools add milliseconds. Milestone A measured one whole real-model turn at 12.5 s
(2026-11-09); the provider's latency on this day was about twice that per call.

## Targets (by the rule)

- **Time to first token:** p95 34.41 s × 1.5 = 51.6, rounded up: **95% of turns within 52 s**.
- **Turn success:** 20/20 = 100%, so the highest listed target: **99%**.
- Both over 7 days, with burn-rate alerts: `deploy/observability/rules/slo.yml`.

The time-to-first-token histogram had buckets up to 30 s; 45, 52 and 60 s were added
after this run so the 52 s objective can be counted.

**What this does and does not show.** 20 turns of one model on one machine, on one day:
enough to set a first target with headroom, not to describe the tail. A 52-second
target is close to the 60-second turn deadline, and it reflects the provider's latency
that day; it is revisited with the load test in milestone F.
