# Agent evaluation: quality suite, gpt-6.1-sol

Commit `c365197`, started 2026-11-10T002158Z, prompt `system_v3`, reasoning effort `low`, 1 repetitions of 3 scenarios. Scenarios and checks: `evals/agent/` (file checksums in config.json).

Pass = every deterministic check held and no turn failed. Intervals: 95% cluster bootstrap over scenarios; where it collapses to a point, the Wilson interval over conversations is added.

**Overall:** 3/3 = 1.000 [1.000, 1.000] (Wilson [0.439, 1.000])

| Category | Pass rate |
|---|---|
| credits | 3/3 = 1.000 [1.000, 1.000] (Wilson [0.439, 1.000]) |

| Scenario | Title | Passes | Failure reasons |
|---|---|---|---|
| C1 | A $5 credit backed by the connection history (smoke scenario 3, reworded) | 1/1 | - |
| C4 | A $25 credit approved by an operator | 1/1 | - |
| C10 | Wi-Fi-only evening drops, no credit | 1/1 | - |

Tokens over 3 conversations: 82,622 input (of which 59,894 cached), 1,722 output, 55 embedding.
Cost: $0.0687 with cached input at the cached price; $0.1825 with all input uncached. Cost per resolved conversation (uncached): $0.0608.
Prices: developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier.
Median time per customer turn: 9.2 s.
