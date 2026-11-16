# Latency comparison

| Run or arm | Turns | Answered | TTFT p50 (s) | TTFT p95 (s) | Max (s) | Cost per turn | Cost | Input tokens per turn |
|---|---|---|---|---|---|---|---|---|
| 2026-11-16T214625Z_ab1-baseline_gpt-6.1-sol_7db0d65 | 25 | 25 | 4.23 | 7.55 | 7.70 | $0.00315 | $0.0787 | 7,153 |
| 2026-11-16T215235Z_ab3-baseline_gpt-6.1-sol_7db0d65 | 25 | 25 | 4.02 | 6.47 | 8.31 | $0.00316 | $0.0791 | 7,045 |
| 2026-11-16T214952Z_ab2-prefetch_gpt-6.1-sol_7db0d65 | 25 | 25 | 2.47 | 5.09 | 6.36 | $0.00630 | $0.1575 | 7,690 |
| 2026-11-16T215557Z_ab4-prefetch_gpt-6.1-sol_7db0d65 | 25 | 25 | 2.36 | 5.70 | 5.95 | $0.00608 | $0.1519 | 7,679 |

Pooled by arm:

| Run or arm | Turns | Answered | TTFT p50 (s) | TTFT p95 (s) | Max (s) | Cost per turn | Cost | Input tokens per turn |
|---|---|---|---|---|---|---|---|---|
| baseline | 50 | 50 | 4.21 | 7.55 | 8.31 | $0.00316 | $0.1578 | 7,099 |
| prefetch | 50 | 50 | 2.37 | 5.70 | 6.36 | $0.00619 | $0.3095 | 7,685 |
