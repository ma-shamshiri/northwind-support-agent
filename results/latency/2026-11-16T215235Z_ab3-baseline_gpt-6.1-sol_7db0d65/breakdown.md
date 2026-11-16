# Latency breakdown (server side)

| Component | p50 (s) | p95 (s) | Mean share of first text |
|---|---|---|---|
| Server time to first reply text | 4.02 | 6.47 | 100% |
| Request before the turn | 0.02 | 0.03 | 1% |
| Model: waiting for the first chunk | 3.29 | 5.68 | 82% |
| Model: generating after the first chunk | 0.42 | 1.23 | 13% |
| Tool calls | 0.02 | 0.81 | 3% |
| of which retrieval | 0.00 | 0.81 | 3% |
| of which the query embedding | 0.00 | 0.80 | 3% |
| Our own code between them | 0.06 | 0.09 | 2% |

Turns: 25; with reply text: 25.
Model calls started before the first text: mean 2.16, max 3; model calls in total: 54.
Per call: duration p50 2.31 s (p95 4.64 s); time to first chunk p50 1.49 s (p95 3.03 s).
Per call: input tokens mean 3261 (90% cached), output mean 52, of which reasoning mean 0.
Steps chosen: respond 25, get_account_summary 5, list_invoices 5, check_outages 5, list_appointments 5, search_knowledge 5, get_device_status 4.
