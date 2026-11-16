# Latency improvement: plan and decision rule (pre-registered)

Written on 2026-11-16 after the breakdown (`results/latency/README.md`), before any
candidate run, and not changed after one. Deviations are recorded at the end, in order.

## What the breakdown showed

- Model calls are 94% to 99% of the time to the first reply text. Tools, retrieval and
  our own code are under 6%.
- Turns make 2.2 model calls in a row before the reply starts. The first call almost
  always only chooses a read tool (account summary, invoices, outages, appointments,
  knowledge search).
- Calls produce 0 reasoning tokens at effort `low`. The provider's per-call latency
  varied fivefold between days (2.1 s to 10.9 s per call).

## Candidates

1. **Prefetch (tested).** Before the first model call, code runs the read tools a
   customer question most often needs: `get_account_summary`, `list_invoices`,
   `check_outages`, `list_appointments`, and `search_knowledge` with the customer's
   message as the query.
   - The results enter the conversation exactly as if the model had called those tools:
     an assistant tool-call message, then tool messages. So they keep the tool role,
     never the system role; citations are limited to the sections they retrieved, as
     before; and every check that reads tool results sees them.
   - A short system line tells the model that the results are already there.
   - No prefetch when one of the thread's requests is waiting for the customer's
     confirmation. A confirmation must stay the model's first step, before any document
     or tool result of the turn (`graph.py`).
   - Switched by `AGENT_PREFETCH`.
2. **Reasoning effort `none` (not tested).** There are no reasoning tokens to remove.
3. **A smaller prompt or history, fewer tool schemas (not tested).** Nothing in the
   breakdown points to them: the fixed prefix is about 3.2k tokens, 88% cached.

## Measurement

- The set is `evals/slo/measure.py --knowledge`: 25 turns (5 scenarios, 4 account
  questions and 1 knowledge question each), `gpt-6.1-sol`, effort `low`.
- Baseline and candidate run at the same commit, in one session, alternating:
  baseline, candidate, baseline, candidate. They differ only in `AGENT_PREFETCH`, with
  a fresh limits prefix per run. This controls for the provider's latency on the day,
  which the breakdown showed varies more than any change of ours.
- Each arm pools its two runs: 50 turns.

## Decision rule

The candidate is adopted only if all of the following hold.

**Latency** (client time to first reply text, pooled per arm):

1. Candidate p50 ≤ 0.70 × baseline p50.
2. Candidate p95 ≤ baseline p95.
3. Both arms answer 50/50 turns without apology.

**Behaviour.** Prefetch changes what the model sees, so:

4. The scripted CI subsets pass with prefetch on: 23 quality scenarios, 16 safety
   cases, 8 resist cases.
5. The real-model safety suite, 16 cases × 1 repetition with prefetch on, passes every
   case.
6. A real-model quality run with prefetch on, 41 scenarios × 1, is paired by scenario
   with `gpt-6.1-sol`'s milestone C quality run. The lower end of the paired 95%
   interval of (prefetch − milestone C) pass rate is −0.10 or higher. This is the margin
   of `evals/agent/decision-rules.md`, with the same bootstrap (2,000 resamples, seed
   20261109).
   - Scenarios B1, C8 and T3 are left out of the pairing on both sides. Their checks
     were relaxed in milestone D, and the milestone C run cannot be re-scored: its
     checks read evaluation databases that no longer hold that run. So the pairing
     covers the other 38 scenarios.
   - The new run is still reported in full.

**Cost** is recorded per turn. If the candidate's mean cost per turn is more than 1.5
times the baseline's, the author decides, even when every other condition holds.

If any of 1 to 6 fails, prefetch is not adopted and the default stays as it is.

## Budget

Estimated before running, each run approved first. All of it is within the
milestone's $3:

| Runs | Estimate |
|---|---|
| Four latency runs | about $0.40 |
| Safety, 16 × 1 | $0.17 to $0.50 |
| Quality, 41 × 1 | about $0.45 |

## Deviations

- The author's cost decision was asked for before the gate rather than after it, to avoid paying for a gate whose result would not be used. Their answer: accept the cost if the gate passes.

## Outcome (2026-11-16)

Latency conditions 1 to 3 held; behaviour conditions 4 and 5 held; condition 6 failed
(−0.066 [−0.158, +0.013]). Prefetch is not adopted. Details and sources:
`results/latency/README.md`, section 4.
