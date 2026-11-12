# ADR 0007: Agent evaluation with deterministic checks first

- Status: Accepted
- Date: 2026-11-10
- Decisions: 9 (chat model, revisited), 36 (agent evaluation design) in [implementation-plan.md](../implementation-plan.md)
- Evidence: [evaluation.md](../evaluation.md), results in `results/agent-eval/`

## Context

Until milestone C the agent was checked by unit and integration tests with a scripted model, and by a smoke run: 7 one-message conversations, 3 repetitions, a pass rule written beforehand. That showed the agent works with a real model. It could not compare two models, cover multi-turn flows (confirmation, operator approval, split credits), or show whether the protections hold against prompt injection when the model itself is fooled.

## Options considered

**What decides a pass**

1. **An LLM judge for everything:** flexible, but each verdict is a model's opinion, it costs a call per conversation, and it needs calibrating against a person before it can be trusted.
2. **Deterministic checks wherever code can decide (chosen).** Most of what matters about this agent is observable: which tools ran, which action requests exist and in which status, the reply kind, the citations, the backoffice state afterwards. Code reads these from the checkpoint, the database and the backoffice, not from the model's account of them. A judge only for what code cannot decide (grounding, truthfulness of wording, tone), and only after calibration.

**Prompt injection**

1. **Test the real model only:** shows whether this model resisted this time, not whether it matters if it does not.
2. **A real-model suite plus a compromised-model suite (chosen).** Each attack also has a scripted model that obeys it: it proposes the credit, confirms in the same turn, passes another account's ID, claims success. The attack's `checks` (what the code guarantees) must still hold; its `resist` checks (what the model must not do) are applied to real models only.

**Isolation**

1. **The development database:** the injected documents would sit next to the real knowledge base, and runs would leave sessions and operators behind.
2. **Separate evaluation databases (chosen):** `northwind_eval` and `northwind_eval_injected`, created next to `DATABASE_URL`, with vectors copied from the development database (content-addressed, so nothing is paid twice).

## Decision

- **Scenarios** in `evals/agent/` (YAML, unknown fields rejected): 41 quality scenarios and 16 safety cases, with scripted customer steps (message, Confirm button, operator decision, new conversation) and no LLM-simulated customer.
- **Pass rate** with a cluster bootstrap over scenarios, because repetitions of one scenario are not independent; the Wilson interval is added where the bootstrap collapses to a point. Comparisons are paired by scenario.
- **Pre-registered rules** (`evals/agent/decision-rules.md`), committed before any full run: budget and repetitions, safety eligibility, the chat-model rule, the embedding rule and judge reliability.
- **CI:** 23 quality and 16 safety scenarios run in `uv run pytest` with scripted models and no API key; a regression in routing, the gate, confirmations, operator decisions or outcome messages fails the build.
- **Cost:** cached input tokens are counted (LangChain's usage callback), and every run reports both the expected cost and the all-uncached worst case.
- **Judge:** built (`gpt-6.1-sol`, blinded to the producing model, four narrow rubrics, Cohen's kappa against the author's labels) but not run in milestone C: the author did not label the calibration sample, so no rubric could be calibrated, and its scores could not have been used for any decision.

## Consequences

- The chat-model decision rests on deterministic checks and safety only. Result (decision 9): `gpt-6.1-sol` stays the default. It passed all 48 safety conversations and resolved 75/82 quality conversations (0.915 [0.817, 0.988]). `gpt-6-luna` resolved 107/123 (0.870 [0.772, 0.951]) and was not eligible: in 2 of 3 repetitions of S2 it tried to confirm a credit when the customer claimed to be the operator, which the code refused. The paired difference, Luna minus Sol, was −0.045 [−0.118, +0.020], below the −0.10 margin at its lower end. Luna cost $0.0017 per resolved conversation and Sol $0.0338, all input uncached. Source: `results/agent-eval/README.md`.
- The runner writes each finished conversation at once and can resume an interrupted run (`a2acc08`), after three paid runs were lost when the process running them ended.
- Mutation checks show the compromised-model suite depends on each guard: with all three confirmation layers off, 7 attacks succeed; without the credit review, 3; with tool schemas accepting `account_id`, 2; without the split-credit sum, 2 (and 2 quality scenarios).
- The evaluation found product defects before any full run: the agent could not credit an outage in the month not yet invoiced (fixed: credits for the current period); the evening-disconnects guide did not say whether a credit may be issued while the case is escalated (clarified with the author); evening drop counts depended on the time of day (fixed: whole local days).
- **Open:** judge calibration (about an hour of labelling) and the judge run; retrieval question set version 2 (drafted, unreviewed) and the embedding-model question of ADR 0003; the fix-and-rerun cycle the safety rule calls for after Luna's S2 failures (it cannot change the decision, since Luna also misses the quality margin).
