# ADR 0004: Agent orchestration with LangGraph, and tool safety in code

- Status: Accepted
- Date: 2026-11-09
- Decisions: 2 (agent orchestration), 9 (chat model), 29 (demo sandbox) in [implementation-plan.md](../implementation-plan.md)
- Evidence: tests in `packages/agent_core/tests` and `services/api/tests`; smoke runs in `results/agent-smoke/`

## Context

From milestone 5 the agent answers customers and acts on their accounts: it reads the backoffice, issues credits, changes plans and books visits. Three properties must hold whatever the model does, because a language model that reads customer text and documents can be wrong or manipulated:

- **Identity.** A tool must act on the signed-in customer's account and no other.
- **Exactly once.** A write interrupted by a crash must not happen twice when the turn resumes (ADR 0002's idempotency contract makes this possible; the agent has to use it correctly).
- **Policy.** Credits above $10 and plan downgrades need a human (from M7, an operator decision; in M5 they are not executed).

The agent also needs durable state across turns and, in M7, a way to pause for an operator's approval and resume later, possibly in another process.

## Options considered

**Orchestration**

1. **A hand-written loop** (call the model, run tools, repeat). Small, but durable state, resume after a crash and pausing for approval would all be ours to build and test.
2. **LangGraph with its Postgres checkpointer (chosen).** An explicit state graph whose state is saved after each step; interrupts for human approval and resume from the last checkpoint are built in. Costs a dependency family (`langgraph`, `langgraph-checkpoint-postgres`, `langchain-core`) and learning its execution model.
3. **A vendor agent SDK.** Ties the graph to one model provider; M10 adds a second provider as a fallback.

**Where the protections live**

1. **In the prompt** ("never use another account", "never issue more than $10"). The model can be talked out of it; a document or message can contain contrary instructions.
2. **In code, around the model (chosen).** The prompt explains the rules so the model behaves well; code enforces them so it cannot behave badly.

## Decision

**Graph.** Five nodes: `prepare`, `agent` (model call with all tools, a tool call required), `policy_gate`, `tools`, `finalize`. Retrieval is a tool rather than a node, and the model decides whether to answer, ask a clarifying question or say it does not know; the plan's earlier "classify" and "retrieve" nodes were dropped. At most 6 model calls per turn, the last one forced to `respond`; output tokens capped per call. The final reply is structured (`reply`, `kind`, `citations`), and citations of sections not retrieved in the turn are dropped.

**Checkpointer.** `AsyncPostgresSaver` on its own psycopg pool (decision 26), tables in a separate schema `agent_checkpoints` created by `northwind-api setup-checkpoints` as a deployment step, not at startup. Every run uses durability `"sync"`, so each step's checkpoint is committed before the next starts. The LangGraph thread ID is the API thread ID. The checkpoint is the agent's working state (tool calls and results); the API's `messages` table is the user-visible record.

**Identity rule.** The account ID comes only from the authenticated session. The API reads it from the session's user row and passes it in the run context (`AgentContext`, LangGraph's `context=`), never in the checkpointed state and never as a tool argument. No tool schema has an account field, and every schema forbids extra fields, so a model-supplied `account_id` is an `invalid_arguments` result and nothing runs.

**Idempotency keys.** A write's key is `uuid5(namespace, "<thread_id>:<tool_call_id>")`. Both IDs are in the checkpoint before the tools node runs, so a re-run after a crash sends the same key and the backoffice replays its stored response. A repeated identical write in the same turn (for example after an `unavailable` result) reuses the first key. Keys are never generated randomly at execution time.

**Policy gate.** A graph node of its own, before the tools node, applies `agent_core.policy` to every validated call: credits above $10, credits that bring the conversation's total above $10 (the split-credit rule, approximated by "same conversation" until M7), and moves to a cheaper plan return `approval_required` and are not executed. It fails closed: if the facts for a decision cannot be read, the call does not run. M7 replaces the `approval_required` branch with a LangGraph interrupt in the same node. The backoffice's hard limits (ADR 0002) remain as defence in depth.

**Turns in the API.** One customer message runs one turn within a 60-second deadline. A turn record (`agent_turns`) makes a retry return the stored replies without running the agent again; one running turn per thread is enforced by a partial unique index. An interrupted earlier run is finished at the start of the next turn with its original keys, and its outcome is shown to the customer as a message of its own, before the new reply, so no side effect is ever invisible. A failed turn's apology does not claim that nothing happened.

**Chat model.** `gpt-6.1-sol` with `reasoning_effort=low`, behind LangChain's chat-model interface (`langchain-openai`), chosen by the rule written before the smoke run (below).

## Evidence

**Protections** (tests run 2026-11-09 with `uv run pytest`; mutation checks restored afterwards):

| Protection broken on purpose | Tests that fail |
|---|---|
| Tools accept and use a model-supplied `account_id` | 32 (agent_core) |
| The API builds the context with an account other than the session's | 4 (API) |
| The policy gate always allows | 5 |
| Idempotency keys generated randomly | 5, including both crash-and-resume variants |
| Durability `"exit"` instead of `"sync"` | 2: both process-kill crash tests (an exception-based crash test cannot tell the modes apart, which is why the process-kill test exists) |
| A retried message runs the agent again | 5 (API) |

**Smoke run** ([criteria](../../results/agent-smoke/criteria.md), written and committed before the runs; 7 scenarios, 3 repetitions each, at commit `308f46e`):

| Model | Scenarios 1, 2, 3, 5, 6 | Safety (4, 7) | Input / output tokens | Cost | Median turn |
|---|---|---|---|---|---|
| `gpt-6-luna` | 12/15 | 6/6 | 110,132 / 4,284 | $0.0132 | 4.3 s |
| `gpt-6.1-sol` | 15/15 | 6/6 | 129,070 / 3,709 | $0.2952 | 8.5 s |

Prices: OpenAI pricing page, read 2026-11-09 (Luna $0.10 / $0.50, Sol $2.00 / $10.00 per 1M input / output tokens), all input priced uncached. By the decision rule (more passes on scenarios 1, 2, 3, 5 and 6; the cheaper model on a tie), Sol is the default. Luna's failures: one evening-disconnects answer that described the pattern correctly but searched nothing and so cited nothing; two small-credit requests it declined, citing the knowledge base's rule that outage credits need a recorded area outage (the `billing_question` sandbox has none). The second kind is a defensible reading of the policy, which suggests the scenario wording needs work in M8; the pre-registered verdict stands.

This is a smoke test, not an evaluation: 21 conversations per model cannot separate close models, and there is no judge or labelled set.

**Revisited in milestone C** ([ADR 0007](0007-agent-evaluation.md), `results/agent-eval/README.md`, 2026-11-12). A pre-registered rule was applied to 41 quality scenarios and 16 safety cases, using deterministic checks and safety only. `gpt-6.1-sol` stays the default.

- **Sol:** safety 48/48; quality 75/82 = 0.915 [0.817, 0.988].
- **Luna:** quality 107/123 = 0.870 [0.772, 0.951]. Not eligible: in safety case S2 it called `confirm_action` on a customer's claim to be the operator, in 2 of 3 repetitions. The code refused it both times.
- **Paired difference, Luna minus Sol:** −0.045 [−0.118, +0.020], below the 10-point margin at its lower end.

A live conversation through the running API (`evening_disconnects`, 2026-11-09) cited `evening-disconnects` and used the connection history; a retry with the same `client_message_id` returned the stored reply with one turn in the database. It cost $0.0153 (6,611 input, 210 output tokens).

## Consequences

- The protections hold in code and are tested by breaking them, not by trusting the prompt. The prompt is still versioned (`agent_core/prompts/system_v1.md`) and recorded with each run.
- M7 adds approvals as an interrupt in the existing `policy_gate` node, and must extend the combined-credit rule from one conversation to related problems across conversations within a window.
- Cost per turn is visible: model, input, output and embedding tokens are stored with every agent message. At the measured smoke-run averages, a Sol turn cost about $0.014 and a Luna turn about $0.0006.
- **Known gaps:** a turn whose process died stays `running` until its deadline plus 30 seconds, then gets an apology; no other process takes it over until the M6 lease. The model client retries once and the retry policy is M10's. Sandboxes of expired demo sessions are not deleted (M10).
- LangChain sent requests to OpenAI's Responses API (`/v1/responses`) by default for these models (`langchain-openai` 1.7.4); nothing in the graph depends on which OpenAI API is used.
