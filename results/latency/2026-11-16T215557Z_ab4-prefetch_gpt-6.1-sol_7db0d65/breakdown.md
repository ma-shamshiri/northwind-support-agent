# Latency breakdown (server side)

| Component | p50 (s) | p95 (s) | Mean share of first text |
|---|---|---|---|
| Server time to first reply text | 2.36 | 5.69 | 100% |
| Request before the turn | 0.02 | 0.03 | 1% |
| Model: waiting for the first chunk | 1.71 | 3.39 | 69% |
| Model: generating after the first chunk | 0.01 | 0.42 | 2% |
| Tool calls | 0.68 | 1.02 | 26% |
| of which retrieval | 0.61 | 0.92 | 24% |
| of which the query embedding | 0.60 | 0.90 | 24% |
| Our own code between them | 0.05 | 0.07 | 2% |

Turns: 25; with reply text: 25.
Model calls started before the first text: mean 1.16, max 2; model calls in total: 29.
Per call: duration p50 2.84 s (p95 4.49 s); time to first chunk p50 1.61 s (p95 2.32 s).
Per call: input tokens mean 6620 (71% cached), output mean 87, of which reasoning mean 0.
Steps chosen: respond 25, get_device_status 4.
