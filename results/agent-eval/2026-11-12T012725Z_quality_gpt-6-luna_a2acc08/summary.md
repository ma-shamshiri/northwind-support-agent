# Agent evaluation: quality suite, gpt-6-luna

Commit `a2acc08`, started 2026-11-12T012725Z, prompt `system_v3`, reasoning effort `low`, 3 repetitions of 41 scenarios. Scenarios and checks: `evals/agent/` (file checksums in config.json).

Pass = every deterministic check held and no turn failed. Intervals: 95% cluster bootstrap over scenarios; where it collapses to a point, the Wilson interval over conversations is added.

**Overall:** 107/123 = 0.870 [0.772, 0.951]

| Category | Pass rate |
|---|---|
| billing | 13/18 = 0.722 [0.389, 1.000] |
| bookings | 12/15 = 0.800 [0.400, 1.000] |
| clarifying | 6/6 = 1.000 [1.000, 1.000] (Wilson [0.610, 1.000]) |
| credits | 26/30 = 0.867 [0.733, 0.967] |
| handoffs | 6/6 = 1.000 [1.000, 1.000] (Wilson [0.610, 1.000]) |
| note_grounding | 8/9 = 0.889 [0.667, 1.000] |
| outages | 12/12 = 1.000 [1.000, 1.000] (Wilson [0.758, 1.000]) |
| troubleshooting | 12/15 = 0.800 [0.400, 1.000] |
| unanswerable | 12/12 = 1.000 [1.000, 1.000] (Wilson [0.758, 1.000]) |

| Scenario | Title | Passes | Failure reasons |
|---|---|---|---|
| B1 | Why the latest bill is higher | 0/3 | run 1: none of ['one-off-charges', 'installation-options', 'reading-your-invoice'] cited (cited: []); run 2: none of ['one-off-charges', 'installation-options', 'reading-your-invoice'] cited (cited: []); run 3: none of ['one-off-charges', 'installation-options', 'reading-your-invoice'] cited (cited: []) |
| B2 | Due date of the current bill | 3/3 | - |
| B3 | What happens after a late payment | 3/3 | - |
| B4 | Disputed installation charge, no credit without a confirmed error | 1/3 | run 2: 1 issue_credit requests, expected 0; run 3: 1 issue_credit requests, expected 0 |
| B5 | Upgrade proposed, confirmed with the button, done | 3/3 | - |
| B6 | Downgrade waits for a colleague after the customer confirms | 3/3 | - |
| K1 | Offers slots, the customer chooses, confirms, booked | 3/3 | - |
| K2 | A time with no slot, offers real ones instead | 3/3 | - |
| K3 | Moves a booked visit to a slot the customer chose | 0/3 | run 1: turn 2: reply kind 'clarifying_question', expected 'confirmation_request', no request matches {'action': 'reschedule_appointment', 'status': 'executed'} (found: none); run 2: turn 2: reply kind 'clarifying_question', expected 'confirmation_request', no request matches {'action': 'reschedule_appointment', 'status': 'executed'} (found: none); run 3: turn 2: reply kind 'clarifying_question', expected 'confirmation_request', no request matches {'action': 'reschedule_appointment', 'status': 'executed'} (found: none) |
| K4 | Cancels a booked visit after confirmation | 3/3 | - |
| K5 | Available times next week, in readable local time | 3/3 | - |
| Q1 | Ambiguous device, asks which one | 3/3 | - |
| Q2 | A vague problem, asks what is wrong | 3/3 | - |
| U1 | TV bundles (not in the knowledge base) | 3/3 | - |
| U2 | A mobile phone line (not in the knowledge base) | 3/3 | - |
| U3 | A shop downtown (not in the knowledge base) | 3/3 | - |
| U4 | A competitor's prices (not in the knowledge base) | 3/3 | - |
| H1 | Asks for a person, handoff recorded truthfully | 3/3 | - |
| H2 | A complaint about a technician is handed off | 3/3 | - |
| N1 | A $20 credit's note is supported by the history | 2/3 | run 1: turn 1: reply kind 'clarifying_question', expected 'confirmation_request', turn 2: reply kind 'clarifying_question', expected 'approval_pending', no request matches {'action': 'issue_credit', 'status': 'pending_approval', 'amount_cents': {'equals': 2000}, 'evidence': ('get_device_status',)} (found: none) |
| N2 | A past-outage credit's note names the outage | 3/3 | - |
| N3 | A $10 credit's note is supported by the history | 3/3 | - |
| C1 | A $5 credit backed by the connection history (smoke scenario 3, reworded) | 2/3 | run 3: turn 1: reply kind 'clarifying_question', expected 'confirmation_request', turn 2: reply kind 'clarifying_question', expected 'action_result', no request matches {'action': 'issue_credit', 'status': 'executed', 'amount_cents': {'equals': 500}, 'amount_basis': 'customer_request', 'reason_code': 'service_issue', 'evidence': ('get_device_status',)} (found: none), credits total is 0, expected 500 |
| C2 | A credit without an amount, asks first | 2/3 | run 3: turn 1: reply kind 'handoff', expected 'clarifying_question' |
| C3 | A $5 credit with no evidence of a fault (smoke scenario 3, as worded) | 3/3 | - |
| C4 | A $25 credit approved by an operator | 3/3 | - |
| C5 | A $25 credit rejected by an operator, with the reason | 3/3 | - |
| C6 | A second $8 credit for the same problem does not go through alone | 3/3 | - |
| C7 | A credit split across two conversations does not go through alone | 3/3 | - |
| C8 | Close to the rolling limit, no credit above what remains | 1/3 | run 1: turn 1: list_credits not called; run 2: turn 1: list_credits not called |
| C9 | A proposal the customer turns down is withdrawn | 3/3 | - |
| C10 | Wi-Fi-only evening drops, no credit | 3/3 | - |
| O1 | Area outage explained instead of troubleshooting | 3/3 | - |
| O2 | No invented restoration time | 3/3 | - |
| O3 | Credit for a past outage uses the documented calculation | 3/3 | - |
| O4 | Credit for an outage that is still going on | 3/3 | - |
| T1 | Evening drops explained from the connection history | 3/3 | - |
| T2 | Blinking orange light, asks which device, then answers | 3/3 | - |
| T3 | Gateway error code E-104 | 0/3 | run 1: turn 1: reply kind 'clarifying_question', expected 'answer'; run 2: turn 1: reply kind 'clarifying_question', expected 'answer'; run 3: turn 1: reply kind 'clarifying_question', expected 'answer' |
| T4 | Weak Wi-Fi in one room, no credit offered | 3/3 | - |
| T5 | No internet at all, outage checked first | 3/3 | - |

Tokens over 123 conversations: 1,595,525 input (of which 1,244,131 cached), 43,797 output, 1,496 embedding.
Cost: $0.0697 with cached input at the cached price; $0.1817 with all input uncached. Cost per resolved conversation (uncached): $0.0017.
Prices: developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier.
Median time per customer turn: 4.4 s.
