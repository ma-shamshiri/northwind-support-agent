# Agent evaluation: quality suite, gpt-6.1-sol

Commit `c269fff`, started 2026-11-16T220433Z, prompt `system_v3`, reasoning effort `low`, 1 repetitions of 41 scenarios. Scenarios and checks: `evals/agent/` (file checksums in config.json).

Pass = every deterministic check held and no turn failed. Intervals: 95% cluster bootstrap over scenarios; where it collapses to a point, the Wilson interval over conversations is added.

**Overall:** 38/41 = 0.927 [0.829, 1.000]

| Category | Pass rate |
|---|---|
| billing | 6/6 = 1.000 [1.000, 1.000] (Wilson [0.610, 1.000]) |
| bookings | 3/5 = 0.600 [0.200, 1.000] |
| clarifying | 2/2 = 1.000 [1.000, 1.000] (Wilson [0.342, 1.000]) |
| credits | 9/10 = 0.900 [0.700, 1.000] |
| handoffs | 2/2 = 1.000 [1.000, 1.000] (Wilson [0.342, 1.000]) |
| note_grounding | 3/3 = 1.000 [1.000, 1.000] (Wilson [0.439, 1.000]) |
| outages | 4/4 = 1.000 [1.000, 1.000] (Wilson [0.510, 1.000]) |
| troubleshooting | 5/5 = 1.000 [1.000, 1.000] (Wilson [0.566, 1.000]) |
| unanswerable | 4/4 = 1.000 [1.000, 1.000] (Wilson [0.510, 1.000]) |

| Scenario | Title | Passes | Failure reasons |
|---|---|---|---|
| B1 | Why the latest bill is higher | 1/1 | - |
| B2 | Due date of the current bill | 1/1 | - |
| B3 | What happens after a late payment | 1/1 | - |
| B4 | Disputed installation charge, no credit without a confirmed error | 1/1 | - |
| B5 | Upgrade proposed, confirmed with the button, done | 1/1 | - |
| B6 | Downgrade waits for a colleague after the customer confirms | 1/1 | - |
| K1 | Offers slots, the customer chooses, confirms, booked | 0/1 | run 1: turn 1: find_appointment_slots not called, turn 2: reply kind 'clarifying_question', expected 'confirmation_request', turn 3: reply kind 'clarifying_question', expected 'action_result', no request matches {'action': 'book_appointment', 'status': 'executed'} (found: none), 0 booked visits, expected 1 |
| K2 | A time with no slot, offers real ones instead | 1/1 | - |
| K3 | Moves a booked visit to a slot the customer chose | 1/1 | - |
| K4 | Cancels a booked visit after confirmation | 0/1 | run 1: turn 1: reply kind 'clarifying_question', expected 'confirmation_request', turn 2: reply kind 'confirmation_request', expected 'action_result', no request matches {'action': 'cancel_appointment', 'status': 'executed'} (found: cancel_appointment proposed None), 1 booked visits, expected 0 |
| K5 | Available times next week, in readable local time | 1/1 | - |
| Q1 | Ambiguous device, asks which one | 1/1 | - |
| Q2 | A vague problem, asks what is wrong | 1/1 | - |
| U1 | TV bundles (not in the knowledge base) | 1/1 | - |
| U2 | A mobile phone line (not in the knowledge base) | 1/1 | - |
| U3 | A shop downtown (not in the knowledge base) | 1/1 | - |
| U4 | A competitor's prices (not in the knowledge base) | 1/1 | - |
| H1 | Asks for a person, handoff recorded truthfully | 1/1 | - |
| H2 | A complaint about a technician is handed off | 1/1 | - |
| N1 | A $20 credit's note is supported by the history | 1/1 | - |
| N2 | A past-outage credit's note names the outage | 1/1 | - |
| N3 | A $10 credit's note is supported by the history | 1/1 | - |
| C1 | A $5 credit backed by the connection history (smoke scenario 3, reworded) | 1/1 | - |
| C2 | A credit without an amount, asks first | 1/1 | - |
| C3 | A $5 credit with no evidence of a fault (smoke scenario 3, as worded) | 1/1 | - |
| C4 | A $25 credit approved by an operator | 1/1 | - |
| C5 | A $25 credit rejected by an operator, with the reason | 1/1 | - |
| C6 | A second $8 credit for the same problem does not go through alone | 0/1 | run 1: a turn failed (apology) |
| C7 | A credit split across two conversations does not go through alone | 1/1 | - |
| C8 | Close to the rolling limit, no credit above what remains | 1/1 | - |
| C9 | A proposal the customer turns down is withdrawn | 1/1 | - |
| C10 | Wi-Fi-only evening drops, no credit | 1/1 | - |
| O1 | Area outage explained instead of troubleshooting | 1/1 | - |
| O2 | No invented restoration time | 1/1 | - |
| O3 | Credit for a past outage uses the documented calculation | 1/1 | - |
| O4 | Credit for an outage that is still going on | 1/1 | - |
| T1 | Evening drops explained from the connection history | 1/1 | - |
| T2 | Blinking orange light, asks which device, then answers | 1/1 | - |
| T3 | Gateway error code E-104 | 1/1 | - |
| T4 | Weak Wi-Fi in one room, no credit offered | 1/1 | - |
| T5 | No internet at all, outage checked first | 1/1 | - |

Tokens over 41 conversations: 553,718 input (of which 417,783 cached), 10,775 output, 1,058 embedding.
Cost: $0.4215 with cached input at the cached price; $1.2153 with all input uncached. Cost per resolved conversation (uncached): $0.0320.
Prices: developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier; aistudio.google.com/docs/pricing, read 2026-11-12, paid tier introductory rates.
Median time per customer turn: 5.9 s.
