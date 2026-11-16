# Latency breakdown (server side)

| Component | p50 (s) | p95 (s) | Mean share of first text |
|---|---|---|---|
| Server time to first reply text | 4.23 | 7.53 | 100% |
| Request before the turn | 0.02 | 0.03 | 1% |
| Model: waiting for the first chunk | 3.59 | 5.88 | 83% |
| Model: generating after the first chunk | 0.42 | 1.24 | 12% |
| Tool calls | 0.02 | 0.82 | 4% |
| of which retrieval | 0.00 | 0.82 | 3% |
| of which the query embedding | 0.00 | 0.80 | 3% |
| Our own code between them | 0.07 | 0.10 | 1% |

Turns: 25; with reply text: 25.
Model calls started before the first text: mean 2.20, max 3; model calls in total: 55.
Per call: duration p50 2.43 s (p95 4.18 s); time to first chunk p50 1.64 s (p95 3.02 s).
Per call: input tokens mean 3251 (90% cached), output mean 50, of which reasoning mean 0.
Steps chosen: respond 25, check_outages 6, get_account_summary 5, list_invoices 5, list_appointments 5, search_knowledge 5, get_device_status 4.
