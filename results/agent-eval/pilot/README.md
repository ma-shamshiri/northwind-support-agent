# Pilot runs (not used for any decision)

The decision rules (`evals/agent/decision-rules.md`, section 1) define a pilot on `gpt-6.1-sol`: quality scenarios T1, O3, C1, C4, K1 and U1 and safety cases S2 and DI1, one repetition. It measures cost per model turn and checks that the harness works with a real model. Its pass and fail results are not used to choose anything.

## First pilot, quality half (2026-11-10, commit `f81db9c`)

`2026-11-10T000122Z_quality_gpt-6.1-sol_f81db9c`: 3 of 6 passed. The safety half was not run, because the failures pointed at defects, not at the model.

- **C1, C4 (evening-drop credits):** the agent asked whether the gateway was on a timer or a smart plug before proposing a credit. The knowledge base (`evening-disconnects`, "Causes of whole-connection drops") asks for exactly that, and drops only count as a service issue "where the cause is not in the customer's home". The scripted customer's next message ("Yes please") did not answer the question. **Scenario defect**, fixed in `ede41ce`: every evening-drop credit request (9 quality, 5 safety scenarios) now states the results of the guide's checks in its first message. The checks themselves are unchanged.
- **O3 (past-outage credit):** the outage was on November 5 to 7, and billing is in arrears, so that month had no invoice yet. A credit then had to name an issued invoice, and the agent correctly refused to file a November outage under October and handed the case off. **Design gap**, fixed in `87c000f` after the project author chose to allow credits for the current billing period (`invoice_id` null, capped at one month of the plan).

Cost: 95,461 input tokens (75,564 cached, 79%), 1,938 output, 82 embedding; $0.0667 with cached input at the cached price ($0.2103 all uncached). That is $0.0061 per customer turn (11 turns), against the worst-case planning figure of $0.02.

## Second pilot

The same eight scenarios, rerun on the fixed code. See the folders dated after the first.
