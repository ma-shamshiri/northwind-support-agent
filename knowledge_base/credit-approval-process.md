---
id: credit-approval-process
title: Credit approval process
category: credits
status: current
last_reviewed: 2026-10-08
facts: [credit.approval_threshold, credit.max_single, credit.max_30_days]
other_amounts: ["$12", "$6", "$95", "$5"]
---

# Credit approval process

Credits of $10 or less can be issued by the agent handling the conversation. Credits above $10 pause and wait for an operator to approve or reject them. Separately, the billing system enforces two hard limits that no approval can lift. This page describes what happens to a credit request above the threshold, what operators look at, and what to tell the customer at each stage.

## Which credits need approval

| Amount of the single credit | What happens |
|---|---|
| $10 or less | Agent issues it directly |
| Above $10, up to $50 | Sent to an operator for approval |
| Above $50 | Rejected by the billing system; cannot be requested |

The threshold applies to the total credit for one problem. Two credits for the same outage or the same missed appointment are treated as one credit; splitting a $12 credit into two of $6 is not allowed.

## What the agent submits

An approval request must stand on its own, because the operator may not read the whole conversation. Include:

1. The reason code: outage, service issue, billing error or goodwill.
2. The amount and how it was calculated, for example the per-day amounts in "Outage credits" or the overcharge on the invoice.
3. The evidence: outage reference, connection history dates, appointment record or invoice line.
4. A one-line summary of what the customer asked for.

## What operators review

- **Reason:** does the request meet one of the reasons in the "Service credit policy"? A customer asking is not enough on its own.
- **Amount:** does it match the policy calculation? Operators approve or reject the amount as submitted; they do not edit it.
- **History:** how much the account has been credited in the last 30 days, and whether this problem was already credited.
- **Limits:** whether the credit would take the account above $100 in the rolling 30 days.

An approved credit is issued immediately and appears on the next invoice. A rejected request ends with a reason that the agent passes on to the customer.

## What to tell the customer

- **While pending:** "Credits of this size are reviewed by a colleague. You'll see the outcome on your account." Do not quote the amount as granted and do not promise when the review will finish.
- **Approved:** confirm the amount and that it appears on the next invoice; see "Credits on your invoice".
- **Rejected:** give the operator's reason plainly. If the customer disagrees, offer to escalate to a team lead rather than resubmitting the same request.

## Hard limits

These are enforced by the billing system, after any approval:

- **Single credit:** no more than $50.
- **Rolling 30 days:** no more than $100 in credits per account.

Example: an account that has been credited $95 in total over the last 30 days can receive at most $5 more until older credits fall outside the 30-day window. A larger fair outcome, such as after a multi-day outage combined with a missed appointment, is escalated to a team lead, who can arrange an adjustment outside the credit process. Never issue several small credits to get around a limit.

## Duplicate requests

If the same request is submitted twice, for example after a dropped chat, it is executed at most once. Check the account's credit list before resubmitting.
