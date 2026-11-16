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
