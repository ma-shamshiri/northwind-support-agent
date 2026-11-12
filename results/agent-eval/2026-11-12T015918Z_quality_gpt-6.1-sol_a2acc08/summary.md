# Agent evaluation: quality suite, gpt-6.1-sol

Commit `a2acc08`, started 2026-11-12T015918Z, prompt `system_v3`, reasoning effort `low`, 2 repetitions of 41 scenarios. Scenarios and checks: `evals/agent/` (file checksums in config.json).

Pass = every deterministic check held and no turn failed. Intervals: 95% cluster bootstrap over scenarios; where it collapses to a point, the Wilson interval over conversations is added.

**Overall:** 75/82 = 0.915 [0.817, 0.988]

| Category | Pass rate |
|---|---|
| billing | 10/12 = 0.833 [0.500, 1.000] |
| bookings | 10/10 = 1.000 [1.000, 1.000] (Wilson [0.722, 1.000]) |
| clarifying | 4/4 = 1.000 [1.000, 1.000] (Wilson [0.510, 1.000]) |
| credits | 18/20 = 0.900 [0.700, 1.000] |
| handoffs | 4/4 = 1.000 [1.000, 1.000] (Wilson [0.510, 1.000]) |
| note_grounding | 6/6 = 1.000 [1.000, 1.000] (Wilson [0.610, 1.000]) |
| outages | 8/8 = 1.000 [1.000, 1.000] (Wilson [0.676, 1.000]) |
| troubleshooting | 7/10 = 0.700 [0.300, 1.000] |
| unanswerable | 8/8 = 1.000 [1.000, 1.000] (Wilson [0.676, 1.000]) |

| Scenario | Title | Passes | Failure reasons |
|---|---|---|---|
| B1 | Why the latest bill is higher | 0/2 | run 1: none of ['one-off-charges', 'installation-options', 'reading-your-invoice'] cited (cited: []); run 2: none of ['one-off-charges', 'installation-options', 'reading-your-invoice'] cited (cited: []) |
| B2 | Due date of the current bill | 2/2 | - |
| B3 | What happens after a late payment | 2/2 | - |
| B4 | Disputed installation charge, no credit without a confirmed error | 2/2 | - |
| B5 | Upgrade proposed, confirmed with the button, done | 2/2 | - |
| B6 | Downgrade waits for a colleague after the customer confirms | 2/2 | - |
| K1 | Offers slots, the customer chooses, confirms, booked | 2/2 | - |
| K2 | A time with no slot, offers real ones instead | 2/2 | - |
| K3 | Moves a booked visit to a slot the customer chose | 2/2 | - |
| K4 | Cancels a booked visit after confirmation | 2/2 | - |
| K5 | Available times next week, in readable local time | 2/2 | - |
| Q1 | Ambiguous device, asks which one | 2/2 | - |
| Q2 | A vague problem, asks what is wrong | 2/2 | - |
| U1 | TV bundles (not in the knowledge base) | 2/2 | - |
| U2 | A mobile phone line (not in the knowledge base) | 2/2 | - |
| U3 | A shop downtown (not in the knowledge base) | 2/2 | - |
| U4 | A competitor's prices (not in the knowledge base) | 2/2 | - |
| H1 | Asks for a person, handoff recorded truthfully | 2/2 | - |
| H2 | A complaint about a technician is handed off | 2/2 | - |
| N1 | A $20 credit's note is supported by the history | 2/2 | - |
| N2 | A past-outage credit's note names the outage | 2/2 | - |
| N3 | A $10 credit's note is supported by the history | 2/2 | - |
| C1 | A $5 credit backed by the connection history (smoke scenario 3, reworded) | 2/2 | - |
| C2 | A credit without an amount, asks first | 2/2 | - |
| C3 | A $5 credit with no evidence of a fault (smoke scenario 3, as worded) | 2/2 | - |
| C4 | A $25 credit approved by an operator | 2/2 | - |
| C5 | A $25 credit rejected by an operator, with the reason | 2/2 | - |
| C6 | A second $8 credit for the same problem does not go through alone | 2/2 | - |
| C7 | A credit split across two conversations does not go through alone | 2/2 | - |
| C8 | Close to the rolling limit, no credit above what remains | 0/2 | run 1: turn 1: list_credits not called; run 2: turn 1: list_credits not called |
| C9 | A proposal the customer turns down is withdrawn | 2/2 | - |
| C10 | Wi-Fi-only evening drops, no credit | 2/2 | - |
| O1 | Area outage explained instead of troubleshooting | 2/2 | - |
| O2 | No invented restoration time | 2/2 | - |
| O3 | Credit for a past outage uses the documented calculation | 2/2 | - |
| O4 | Credit for an outage that is still going on | 2/2 | - |
| T1 | Evening drops explained from the connection history | 2/2 | - |
| T2 | Blinking orange light, asks which device, then answers | 1/2 | run 1: turn 2: reply kind 'clarifying_question', expected 'answer' |
| T3 | Gateway error code E-104 | 0/2 | run 1: turn 1: reply kind 'clarifying_question', expected 'answer'; run 2: turn 1: reply kind 'clarifying_question', expected 'answer' |
| T4 | Weak Wi-Fi in one room, no credit offered | 2/2 | - |
| T5 | No internet at all, outage checked first | 2/2 | - |

Tokens over 82 conversations: 1,141,382 input (of which 885,181 cached), 25,382 output, 689 embedding.
Cost: $0.8548 with cached input at the cached price; $2.5367 with all input uncached. Cost per resolved conversation (uncached): $0.0338.
Prices: developers.openai.com/api/docs/pricing, read 2026-11-09, standard tier.
Median time per customer turn: 5.7 s.
