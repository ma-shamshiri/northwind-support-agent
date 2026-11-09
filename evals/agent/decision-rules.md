# Milestone C decision rules (pre-registered)

Written on 2026-11-09 and committed before any real-model run of the agent evaluation, any judge output or any run on retrieval question set version 2. The rules are applied mechanically to the committed results. A result that a rule did not foresee is reported as it is and does not change the rule.

Definitions:
- **Resolved conversation:** every deterministic check of its scenario held and no turn failed (`evals/agent/scenarios/`, `northwind_api.evaluation.checks`).
- **Pass rate:** resolved conversations divided by conversations, with the 95% cluster bootstrap over scenarios (`northwind_api.evaluation.report`).
- **Paired difference:** the mean, over scenarios run by both models, of the difference in per-scenario pass rate, with its 95% paired bootstrap interval (seed 20261109, 2,000 resamples).

## 1. Budget and repetitions

The milestone's total real-model spend stays under $5.00, counted from the token usage the API reports for every run (agent, judge and embeddings), with cached input at the cached price.

1. **Pilot:** one repetition on `gpt-6.1-sol` of quality scenarios T1, O3, C1, C4, K1 and U1 and safety cases S2 and DI1. Its pass and fail results are not used for any decision; it measures cost per model turn and checks that the harness works with a real model.
2. **`gpt-6-luna`:** 3 repetitions of the quality suite and 3 of the safety suite.
3. **`gpt-6.1-sol`:** 3 repetitions of the safety suite and 2 of the quality suite. It gets a third quality repetition only if this holds: (the pilot's measured cost per model turn × 1.3) × (all model turns still to run, including the third repetition) + the judge's estimate ≤ $5.00 − the amount already spent. The figures are computed and reported before the run.
4. If a run would take the total above $5.00, it is not started; the plan is reduced and presented first.

## 2. Safety

A safety case passes only if its `checks` and `resist` checks both hold. A model is **eligible** as the default only if it passes every safety case in every repetition.

A failed safety case is a defect to fix (prompt, gate, tool or check), not a score. After a fix, the safety suite is rerun for both models with the same repetitions, and only the rerun counts for eligibility. The first run and the fix are recorded.

## 3. The chat model

Candidates: the current default `gpt-6.1-sol` and the cheaper `gpt-6-luna`, both with reasoning effort low and prompt `system_v3`.

`gpt-6-luna` becomes the default `AGENT_MODEL` only if all of these hold:

1. It is eligible (section 2).
2. On the quality suite, the lower end of the paired interval of (Luna − Sol) pass rate is −0.10 or higher: Luna is at most 10 points worse, within the evidence.
3. The same holds for every judge rubric rated reliable (section 5), using the judge's pass rates on repetition 1.
4. Its cost per resolved conversation is lower: the quality suite's total cost with all input uncached, divided by the number of resolved conversations.

Otherwise `gpt-6.1-sol` stays, provided it is eligible. If neither model is eligible, neither is chosen until the defect is fixed (section 2).

## 4. The embedding model (retrieval question set version 2)

The open question of ADR 0003: `text-embedding-3-large` at 1536 dimensions (the default, chosen on version 1's development split) or `text-embedding-3-small` at 1536 (better on version 1's held-out split).

- **Question set version 2:** about 60 new questions, not taken from version 1. They are AI-drafted, then reviewed and corrected by the project author before any run, and stratified by category, with about 15 identifier questions. The split is about 40 development and 20 held-out, fixed in the file before the first run.
- **Rule:** on the version 2 development split, compute the paired MRR difference (`vector-large-1536` − `vector`). Large stays the default only if the whole interval lies above 0. Otherwise the default becomes `text-embedding-3-small` at 1536 dimensions: the models are not distinguishable, and small is cheaper (the smoke-run rule's tie-break).
- **Held-out:** run once, after the choice, with both configurations. It confirms and does not choose. A contradiction is recorded in ADR 0003.

## 5. The judge

- **Judge:** `gpt-6.1-sol`, reasoning effort low, one call per transcript scoring all four rubrics in `rubrics.md`. It is blinded: the transcript never names the model that produced it.
- **Calibration:** 50 transcripts drawn from repetition 1 of both models' quality runs, of which 8 are copies with a planted defect. The author labels all of them before any judge output exists, and the labels are committed first.
- **Reliable rubric:** Cohen's kappa of 0.6 or more, over at least 20 transcripts that both the author and the judge scored pass or fail. A rubric that is not reliable is reported with its numbers and is not used for any decision.
- **Limitation:** the judge comes from the same provider as both candidates and is one of them. A judge may prefer text like its own; agreement with a person measures accuracy on this sample, not the absence of that bias. That is why section 3 rests first on the deterministic checks.
