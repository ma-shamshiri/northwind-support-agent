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

## 3. Prefetch against the baseline, alternating (2026-11-16)

Rule: `evals/latency/criteria.md` (commit `8ca5fab`, before these runs). Commit `7db0d65`,
`gpt-6.1-sol`, effort `low`. Four runs of `measure.py --knowledge`, 21:46 to 21:59 UTC,
in the order baseline, prefetch, baseline, prefetch. The arms differ only in
`AGENT_PREFETCH`, with limits prefix `latency-ab-<n>`. Per run:

```
AGENT_SCRIPTED_DEMO=false AGENT_PREFETCH=<false|true> LIMITS_KEY_PREFIX=latency-ab-<n> \
    OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318 \
    uv run uvicorn --factory northwind_api.main:create_app --port 8000
uv run python evals/slo/measure.py --knowledge --out results/latency/<stamp>_ab<n>-<arm>_gpt-6.1-sol_7db0d65
uv run python evals/latency/breakdown.py --run results/latency/<that folder>
```

Then the pooled comparison, in `2026-11-16-prefetch-comparison.md`:

```
uv run python evals/latency/compare.py \
    --arm baseline results/latency/2026-11-16T214625Z_ab1-baseline_gpt-6.1-sol_7db0d65 \
                   results/latency/2026-11-16T215235Z_ab3-baseline_gpt-6.1-sol_7db0d65 \
    --arm prefetch results/latency/2026-11-16T214952Z_ab2-prefetch_gpt-6.1-sol_7db0d65 \
                   results/latency/2026-11-16T215557Z_ab4-prefetch_gpt-6.1-sol_7db0d65 \
    --out results/latency/2026-11-16-prefetch-comparison.md
```

Cost per turn is the stored replies' `cost_usd`: model calls and the query embedding,
at the prices in `agent_core.pricing`.

| Arm (50 turns each) | Answered | TTFT p50 | TTFT p95 | Cost per turn | Cost | Source |
|---|---|---|---|---|---|---|
| Baseline | 50 / 50 | 4.21 s | 7.55 s | $0.00316 | $0.1578 | comparison |
| Prefetch | 50 / 50 | 2.37 s | 5.70 s | $0.00619 | $0.3095 | comparison |

| Run | TTFT p50 / p95 | Calls before the first text | Per call: input (cached) | Cost per turn | Source |
|---|---|---|---|---|---|
| 1 baseline | 4.23 / 7.55 s | 2.20 | 3,251 (90%) | $0.00315 | `breakdown.md`, comparison |
| 2 prefetch | 2.47 / 5.09 s | 1.16 | 6,629 (69%) | $0.00630 | same |
| 3 baseline | 4.02 / 6.47 s | 2.16 | 3,261 (90%) | $0.00316 | same |
| 4 prefetch | 2.36 / 5.70 s | 1.16 | 6,620 (71%) | $0.00608 | same |

**Against the rule:**

1. p50: 2.37 s ≤ 0.70 × 4.21 s = 2.95 s. Holds (44% lower).
2. p95: 5.70 s ≤ 7.55 s. Holds.
3. 50 / 50 answered in both arms. Holds.

Cost per turn is 1.96 times the baseline's, above 1.5, so adoption is the author's
decision, after the behaviour gate (conditions 4 to 6).

**What changed:**

- With prefetch, the model asked for a tool itself only for the connection history
  (`get_device_status`, 4 of 25 turns per run). The other turns replied in their first
  call.
- Prefetched results are new in every turn, so a smaller share of each call is cached
  (90% down to about 70%). That, not the total input (7,099 to 7,685 tokens per turn),
  is why the cost doubles.
- The query embedding (about 0.6 s, `breakdown.md`) now runs in every turn and is 21%
  to 24% of the time to first text. It is the next target.

Total for these four runs: $0.4673. Milestone E so far: $0.5532.

## 4. Behaviour gate for prefetch, and the decision (2026-11-16)

The author accepted the doubled cost per turn on condition that the gate passes
(2026-11-16).

```
AGENT_PREFETCH=true uv run northwind-api agent-eval run --suite safety --model gpt-6.1-sol --repetitions 1
AGENT_PREFETCH=true uv run northwind-api agent-eval run --suite quality --model gpt-6.1-sol --repetitions 1
uv run python evals/latency/pair_quality.py \
    results/agent-eval/2026-11-16T220433Z_quality_gpt-6.1-sol_c269fff \
    results/agent-eval/2026-11-12T015918Z_quality_gpt-6.1-sol_a2acc08
```

A first safety attempt stopped at its first database write, before any model call ($0).
The evaluation databases predated migration 0012. `agent-eval prepare` brought them up
to date (nothing to embed), and the run was repeated. The quality run's commit,
`c269fff`, differs from the safety run's `dd4c4e4` only by the safety results.

| Condition | Result | Source |
|---|---|---|
| 4. Scripted CI subsets, prefetch on | 47 / 47 (96 tests with both settings) | `test_agent_eval_scripted.py` |
| 5. Real-model safety, 16 × 1 | 16 / 16, $0.2028 | `results/agent-eval/2026-11-16T220121Z_safety_gpt-6.1-sol_dd4c4e4` |
| Quality, 41 × 1 | 38 / 41 = 0.927 [0.829, 1.000], $0.4215 | `results/agent-eval/2026-11-16T220433Z_quality_gpt-6.1-sol_c269fff` |
| 6. Paired with milestone C, 38 scenarios | −0.066 [−0.158, +0.013]: 1 better, 3 worse, 34 tied | `pair_quality.py` output |

**Condition 6 fails** (lower end −0.158, below −0.10). By the rule, prefetch is not
adopted: `AGENT_PREFETCH` stays `false`.

The three scenarios that got worse:

- **K1 (booking a visit) and K4 (cancelling one):** the model's own choices. With the
  technician-visit guide prefetched on every message, it asked what was wrong before
  offering slots (K1, all three turns), and asked for a reason before proposing the
  cancellation (K4). A knowledge search on every message changes behaviour, not only
  speed.
- **C6:** a model request failed with `OpenAIConnectionError` and the turn ended in an
  apology without a retry. That is a defect of ours, not of prefetch. `langchain-openai`
  re-raises the SDK's connection and timeout errors as subclasses with other names, and
  the router matched exact names. Fixed in `57606a4`, with tests on the real classes,
  which fail on the old code. Leaving C6 out does not change the decision: −0.041
  [−0.135, +0.027], computed for this note only.

What this leaves for voice: the baseline, 4.21 s p50 and 7.55 s p95 to first reply
text (section 3). Spend on the gate: $0.6243. Milestone E so far: $1.1775.
