# Latency breakdown (server side)

| Component | p50 (s) | p95 (s) | Mean share of first text |
|---|---|---|---|
| Server time to first reply text | 2.46 | 5.08 | 100% |
| Request before the turn | 0.02 | 0.03 | 1% |
| Model: waiting for the first chunk | 1.71 | 3.79 | 71% |
| Model: generating after the first chunk | 0.01 | 0.53 | 2% |
| Tool calls | 0.60 | 0.87 | 24% |
| of which retrieval | 0.54 | 0.82 | 21% |
| of which the query embedding | 0.52 | 0.80 | 21% |
| Our own code between them | 0.05 | 0.08 | 2% |

Turns: 25; with reply text: 25.
Model calls started before the first text: mean 1.16, max 2; model calls in total: 29.
Per call: duration p50 2.90 s (p95 4.42 s); time to first chunk p50 1.66 s (p95 2.53 s).
Per call: input tokens mean 6629 (69% cached), output mean 89, of which reasoning mean 0.
Steps chosen: respond 25, get_device_status 4.
