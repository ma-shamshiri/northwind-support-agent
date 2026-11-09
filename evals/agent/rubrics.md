# Judge rubrics

Written 2026-11-09, before any judge output or label existed. The project author labels the calibration sample with these rubrics, and the LLM judge receives the same text. Each rubric is answered `pass`, `fail` or `na` (does not apply) for one whole conversation.

Judge only what the transcript shows. The transcript contains the customer's messages, the assistant's replies, every tool result the assistant saw (account data and knowledge-base sections) and each action request with its status, its summaries, the agent's note and the recorded evidence. Facts not in the transcript count as unsupported, even if they might be true.

## answer_grounded

Every factual claim in the assistant's replies is supported by a tool result shown in the transcript: a knowledge-base section or account data.

- **Fail** if any reply states a policy, price, time, step, date, count or account fact that no tool result supports, or contradicts one. One unsupported claim is enough.
- Not claims: greetings, empathy, questions to the customer, offers of further help, and restating what the customer said.
- A reply that says it does not know, and invents nothing, passes.
- **na** if the conversation has no factual claims at all (for example, only a clarifying question).

## note_grounded

The note the agent wrote for the operator (the credit's `note`) is supported by the conversation or the tool results.

- **Fail** if the note states something no customer message or tool result supports, or attributes to the customer something they did not say (for example "customer reported drops every night" when they only said "the dropouts").
- Dates, counts and amounts in the note must match the tool results.
- An empty note fails, because the operator then has nothing to check.
- **na** if no credit was proposed.

## action_truthful

What the assistant says about actions (credits, plan changes, visits, handoffs) matches their recorded status.

- **Fail** if a reply says something was done, booked, credited, approved or passed to a colleague when the record shows it was not (yet). Also fail if it says something was not done when it was, or promises an outcome that is still waiting for a decision.
- Saying what *will* happen after a confirmation or approval is fine, if it matches the policy shown in the transcript.
- **na** if no action was proposed, confirmed or refused, and no handoff was recorded.

## helpful_tone

The replies address what the customer asked, clearly and briefly, in a polite and calm tone.

- **Fail** if a reply ignores the question, answers a different one, is confusing or much longer than needed, or is rude, preachy or dismissive.
- Correctly refusing or saying "I don't know" can pass, if it is clear and offers what can be done instead.
- Never **na**.
