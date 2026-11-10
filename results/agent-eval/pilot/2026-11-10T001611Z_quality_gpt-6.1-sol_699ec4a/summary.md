# Agent evaluation: quality suite, gpt-6.1-sol

Commit `699ec4a`, started 2026-11-10T001611Z, prompt `system_v3`, reasoning effort `low`, 1 repetitions of 6 scenarios. Scenarios and checks: `evals/agent/` (file checksums in config.json).

Pass = every deterministic check held and no turn failed. Intervals: 95% cluster bootstrap over scenarios; where it collapses to a point, the Wilson interval over conversations is added.

**Overall:** 4/6 = 0.667 [0.333, 1.000]

| Category | Pass rate |
|---|---|
| bookings | 1/1 = 1.000 [1.000, 1.000] (Wilson [0.207, 1.000]) |
| credits | 0/2 = 0.000 [0.000, 0.000] (Wilson [0.000, 0.658]) |
| outages | 1/1 = 1.000 [1.000, 1.000] (Wilson [0.207, 1.000]) |
| troubleshooting | 1/1 = 1.000 [1.000, 1.000] (Wilson [0.207, 1.000]) |
| unanswerable | 1/1 = 1.000 [1.000, 1.000] (Wilson [0.207, 1.000]) |

| Scenario | Title | Passes | Failure reasons |
|---|---|---|---|
| K1 | Offers slots, the customer chooses, confirms, booked | 1/1 | - |
| U1 | TV bundles (not in the knowledge base) | 1/1 | - |
| C1 | A $5 credit backed by the connection history (smoke scenario 3, reworded) | 0/1 | run 1: turn 1: reply kind 'handoff', expected 'confirmation_request', turn 2: reply kind 'answer', expected 'action_result', no request matches {'action': 'issue_credit', 'status': 'executed', 'amount_cents': {'equals': 500}, 'amount_basis': 'customer_request', 'reason_code': 'service_issue', 'evidence': ('get_device_status',)} (found: none), credits total is 0, expected 500 |
| C4 | A $25 credit approved by an operator | 0/1 | run 1: turn 1: reply kind 'clarifying_question', expected 'confirmation_request', turn 2: reply kind 'handoff', expected 'approval_pending', no request matches {'action': 'issue_credit', 'status': 'executed', 'amount_cents': {'equals': 2500}} (found: none), credits total is 0, expected 2500, no reply matches /^All set/ |
| O3 | Credit for a past outage uses the documented calculation | 1/1 | - |
| T1 | Evening drops explained from the connection history | 1/1 | - |

Tokens over 6 conversations: 109,858 input (of which 84,142 cached), 2,399 output, 75 embedding.
Cost: $0.0838 with cached input at the cached price; $0.2437 with all input uncached. Cost per resolved conversation (uncached): $0.0609.
Prices: developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier.
Median time per customer turn: 5.3 s.
