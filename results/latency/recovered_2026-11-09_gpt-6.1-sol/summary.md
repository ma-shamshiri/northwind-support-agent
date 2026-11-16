# Recovered from checkpoints

| Part of the turn | p50 (s) | p95 (s) | Mean share of the turn |
|---|---|---|---|
| Whole turn (start to finish) | 7.60 | 13.38 | 100% |
| Model calls | 7.45 | 12.56 | 95% |
| Tool calls | 0.10 | 1.29 | 4% |
| Our own code (prepare, gate, finalize, checkpoints) | 0.04 | 0.09 | 1% |

Turns: 28; model calls: 79 (2.82 per turn); APIs: response.
Per call: duration p50 2.50 s, p95 4.65 s.
Per call: input tokens mean 2398 (77% cached); output mean 64; reasoning mean 1, max 32.
