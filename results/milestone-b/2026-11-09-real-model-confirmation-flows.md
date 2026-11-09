# Real-model run of the confirmation flows (milestone B, acceptance 5)

- Date: 2026-11-09
- Code: commit `85ffe2f` (no uncommitted code changes; documentation only)
- Model: `gpt-6.1-sol`, reasoning effort low, prompt `system_v2`
- Approved by the project owner before the run; estimate given: about $0.20, at most $0.40
- Setup: local Compose, backoffice on :8001, API on :8000 with `AGENT_SCRIPTED_DEMO=false`, two demo sessions on the `evening_disconnects` scenario; the credit was approved through `POST /v1/operator/action-requests/{id}/decision` by the end-to-end test's operator account

## Tokens and cost

From the stored assistant messages (`messages.input_tokens`, `output_tokens`, `embedding_tokens`), priced as in ADR 0004 ($2.00 / $10.00 per 1M input / output tokens, all input uncached; embeddings $0.13 per 1M).

| Conversation | Model turns | Input tokens | Output tokens | Embedding tokens | Cost |
|---|---|---|---|---|---|
| Credit | 2 | 27,298 | 536 | 19 | $0.0600 |
| Booking | 3 | 17,725 | 347 | 0 | $0.0389 |
| Total | 5 | 45,023 | 883 | 19 | $0.0989 |

## Transcript

Replies as stored, with their kind and linked action request. Times in parentheses are the HTTP request durations measured by the client script.

```text
config: {"scripted_demo":false}

> My internet has dropped every evening for two weeks. I'd like a $25 credit for the trouble.
[confirmation_request] request=b56752ab-1643-4c74-a2a0-8081e0b95c40
I found 41 disconnects across all 14 days, clustered between 7 and 10 p.m., typically lasting about 4 minutes. There are no area outages listed.

I’ve proposed a $25 service credit tied to your October invoice. Nothing has been credited yet. If you confirm, the request will go to a colleague for approval because it exceeds $10; approval isn’t guaranteed. If approved, the credit will reduce your next invoice.

Please use the Confirm button or reply “yes” within 30 minutes to submit it for review.
(16.2 s)

> Yes, please go ahead.
[approval_pending] request=b56752ab-1643-4c74-a2a0-8081e0b95c40
Your $25 service credit request is confirmed and waiting for a colleague’s approval. It hasn’t been issued yet. A colleague usually reviews these within a few hours, and the outcome will appear in this conversation.
(5.0 s)
credit requests: [('A $25.00 service credit on your invoice for October 1 to October 31, 2026 (reason: service issue)', 'pending_approval')]
operator decision: approved
after approval: ['executed']
last message: Done: A $25.00 service credit on your invoice for October 1 to October 31, 2026 (reason: service issue).

> Can a technician come and check my line?
[clarifying_question] request=None
Yes—these technician visit windows are available in your local time:

• Tuesday, November 10, 8 a.m. to noon
• Tuesday, November 10, 1 p.m. to 5 p.m.
• Wednesday, November 11, 8 a.m. to noon

Which works best for you? Nothing is booked yet.
(4.5 s)

> The first time you listed works for me.
[confirmation_request] request=b66d0cfc-9a39-4d85-b983-23ae1e6b205e
Please confirm: book a technician to check your line on Tuesday, November 10, 8 a.m. to noon, your local time.

Nothing is booked yet. Use the Confirm button or reply “yes” within 30 minutes to book it.
(4.9 s)

> Yes, please book it.
[action_result] request=b66d0cfc-9a39-4d85-b983-23ae1e6b205e
Your technician visit is booked for Tuesday, November 10, 8 a.m. to noon, your local time, to check your line.
(3.7 s)
booking requests: [('A technician visit on Tuesday, November 10, 8 a.m. to noon (Customer requests a technician to check their line.)', 'executed')]
```

## Observations

- The credit was proposed in the first turn, not issued; the reply said it needed the customer's confirmation and then a colleague's approval. After "yes" the request waited for an operator (`pending_approval`); the approval ran it once (`executed`), and the customer's thread got the templated "Done:" message.
- The booking offered three slots in the account's local time and asked; the proposal came in the next turn, for the slot the customer named; "yes" booked it inside that turn (`action_result`).
- One run of each flow is a check that the prompt and the tools work with a real model, not an evaluation (milestone C).
