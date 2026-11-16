# Recovered from checkpoints

| Part of the turn | p50 (s) | p95 (s) | Mean share of the turn |
|---|---|---|---|
| Whole turn (start to finish) | 22.42 | 36.88 | 100% |
| Model calls | 22.32 | 36.70 | 99% |
| Tool calls | 0.04 | 0.12 | 0% |
| Our own code (prepare, gate, finalize, checkpoints) | 0.07 | 0.08 | 0% |

Turns: 20; model calls: 44 (2.20 per turn); APIs: response.
Per call: duration p50 10.90 s, p95 14.98 s.
Per call: input tokens mean 3153 (91% cached); output mean 38; reasoning mean 0, max 0.
