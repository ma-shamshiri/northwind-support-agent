# Latency investigation (milestone E)

Where the time before a reply goes, and what changed it. The rule for deciding on
changes is `evals/latency/criteria.md`, committed before any candidate run.

## 1. Milestone D, recovered from checkpoints (2026-11-16)

The milestone D traces are gone: Tempo keeps 48 hours (`deploy/observability/tempo.yaml`)
and the SLO run did not record turn IDs. The API database still holds those turns and
their LangGraph checkpoints. Durability `sync` writes one checkpoint per graph step, so
each step's duration and the provider's usage report for each model call survive.

```
uv run python evals/latency/recover_checkpoints.py --start 2026-11-12T14:58:00+00:00 \
    --end 2026-11-12T15:09:00+00:00 --model gpt-6.1-sol \
    --out results/latency/recovered_2026-11-12_slo_gpt-6.1-sol
uv run python evals/latency/recover_checkpoints.py --start 2026-11-09T00:00:00+00:00 \
    --end 2026-11-10T00:00:00+00:00 --model gpt-6.1-sol \
    --out results/latency/recovered_2026-11-09_gpt-6.1-sol
```

| | 2026-11-12, SLO run (20 turns) | 2026-11-09, milestones M5 to B (28 turns) | Source |
|---|---|---|---|
| Turn duration p50 / p95 | 22.42 / 36.88 s | 7.60 / 13.38 s | `summary.md` of each folder |
| Share of the turn in model calls | 99% | 95% | same |
| Share in tool calls / our own code | 0% / 0% | 4% / 1% | same |
| Model calls per turn | 2.20 | 2.82 | same |
| Per call duration p50 / p95 | 10.90 / 14.98 s | 2.50 / 4.65 s | same |
| Input tokens per call (cached) | 3,153 (91%) | 2,398 (77%) | same |
| Output tokens per call | 38 | 64 | same |
| Reasoning tokens per call | 0 (max 0) | 1 (max 32) | same |
| API | Responses | Responses | `api` field |

What this shows:

- **Almost all the time is model calls.** Tools, retrieval and our own code together are
  under 5% on both days.
- **The calls are not slow because of reasoning or generation.** On 2026-11-12, calls
  produced about 38 output tokens, none of them reasoning, and still took 11 s each.
  The same model, prompt and effort took 2.5 s per call on 2026-11-09. The difference is
  the provider's latency on the day, which we do not control. Lowering reasoning effort
  can save little: there is almost no reasoning to remove.
- **Every SLO turn spent one whole call choosing a data tool** before the reply call:
  `get_account_summary`, `list_invoices`, `list_appointments` and `check_outages` 5 times
  each, `get_device_status` 4 times. Then `respond` 20 times. The time to first text is
  roughly (number of calls before the reply) × (the provider's per-call latency).
- **So the lever we control is the number of sequential calls before the reply text.**

What it does not show: time to first token per call, the request's own work before the
turn started, and the per-call split between waiting and generating. Milestone E's
spans record these from now on. The 2026-11-09 turns are different conversations
(smoke runs, milestone A and B checks), so that column compares per-call latency, not
turn latency.

## 2. Baseline with the new spans (2026-11-16)

```
AGENT_SCRIPTED_DEMO=false LIMITS_KEY_PREFIX=latency-baseline-1 \
    OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 \
    uv run uvicorn --factory northwind_api.main:create_app --port 8000
uv run python evals/slo/measure.py --knowledge \
    --out results/latency/2026-11-16T212556Z_baseline_gpt-6.1-sol_89fc34e
uv run python evals/latency/breakdown.py \
    --run results/latency/2026-11-16T212556Z_baseline_gpt-6.1-sol_89fc34e
```

Commit `89fc34e`, `gpt-6.1-sol`, reasoning effort `low`, prompt `system_v3`; the 20 SLO
turns plus 5 knowledge questions (`--knowledge`), 21:25 to 21:29 UTC. The run's own
limits prefix keeps it clear of the demo-session limit (a first attempt was refused
429 on its first session, before any model call: $0). A scripted-model dry run checked
the pipeline first (not kept). Cost $0.0859, from the stored replies' `cost_usd`.

| Measure | Value | Source |
|---|---|---|
| Turns answered without apology | 25 / 25 | `summary.md` |
| Client time to first reply text p50 / p95 / max | 3.90 / 6.04 / 6.87 s | `summary.md` |
| Model calls before the first text, mean (max) | 2.20 (3) | `breakdown.md` |
| Share of the first text in model calls | 94% | `breakdown.md` |
| Share in tools (with retrieval) / our own code / before the turn | 4% / 2% / 1% | `breakdown.md` |
| Per call duration p50 / p95 | 2.12 / 3.62 s | `breakdown.md` |
| Per call input tokens (cached), output, reasoning | 3,263 (88%), 51, 0 | `breakdown.md` |

The provider was about five times faster than on 2026-11-12 (per call 2.12 s against
10.90 s), so this run and milestone D's cannot be compared directly; each candidate is
therefore measured against a fresh baseline in the same session
(`evals/latency/criteria.md`).

Known limitation of this run: the `first_chunk` event marks the provider's first stream
event, which may carry no output (the Responses API sends metadata first), so the split
between "waiting" and "generating" here is not reliable. Corrected for later runs:
the event now marks the first chunk with output.
