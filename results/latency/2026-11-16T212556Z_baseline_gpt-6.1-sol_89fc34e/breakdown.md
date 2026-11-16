# Latency breakdown (server side)

| Component | p50 (s) | p95 (s) | Mean share of first text |
|---|---|---|---|
| Server time to first reply text | 3.90 | 6.04 | 100% |
| Request before the turn | 0.02 | 0.03 | 1% |
| Model: waiting for the first chunk | 1.44 | 2.59 | 37% |
| Model: generating after the first chunk | 2.25 | 3.26 | 57% |
| Tool calls | 0.02 | 0.72 | 4% |
| of which retrieval | 0.00 | 0.72 | 3% |
| of which the query embedding | 0.00 | 0.70 | 3% |
| Our own code between them | 0.06 | 0.09 | 2% |

Turns: 25; with reply text: 25.
Model calls started before the first text: mean 2.20, max 3; model calls in total: 55.
Per call: duration p50 2.12 s (p95 3.62 s); time to first chunk p50 0.58 s (p95 1.17 s).
Per call: input tokens mean 3263 (88% cached), output mean 51, of which reasoning mean 0.
Steps chosen: respond 25, check_outages 6, get_account_summary 5, list_invoices 5, list_appointments 5, search_knowledge 5, get_device_status 4.
