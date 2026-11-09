---
id: autopay
title: Autopay
category: billing
status: current
last_reviewed: 2026-08-12
facts: [invoice.due_days]
---

# Autopay

Autopay charges each invoice automatically to the customer's default payment method on the due date, 14 days after the invoice is issued. It is optional. Customers who prefer to pay manually can do so; there is no discount or fee either way.

## Setting up autopay

The customer sets up autopay in the app. Agents can explain the steps but cannot switch it on for the customer, because it needs a payment method that only the customer can enter.

1. Open Billing and make sure a card or bank account is saved under Payment methods; see "Payment methods".
2. Select Autopay and turn it on.
3. Choose which saved method to charge, if there is more than one.

Autopay applies from the next invoice that is still open on its due date. If an invoice is already open when the customer turns autopay on, it is charged on its due date as long as that date has not passed. An invoice already past its due date is not charged automatically and must be paid manually.

## When the charge happens

- The invoice is issued on the 1st and the customer is emailed.
- On the due date, normally the 15th, the full invoice total is charged.
- The invoice changes to **paid** once the charge succeeds.

The customer can still pay manually before the due date. If they do, autopay does not charge that invoice again.

## Failed autopay charges

If the charge fails, for example because a card expired or a bank account had insufficient funds:

1. The customer is emailed that the payment failed.
2. The charge is retried automatically 3 days later, using the default method at that time. Updating the card before the retry is the quickest fix.
3. If the retry also fails, the invoice stays open and is not retried again. The customer must pay it manually in the app.

There is no late fee for a failed charge. The usual timeline still applies: a reminder 7 days after the due date and a speed restriction if the invoice is unpaid 30 days after the due date. See "Late payments".

## Turning autopay off

The customer can turn autopay off in the app at any time. If they turn it off before the due date, that invoice is not charged and must be paid manually.

## Disputed amounts

If the customer has disputed a charge, autopay still charges the invoice total unless billing has adjusted the invoice. Suggest the customer pays the undisputed part manually and turns autopay off for that month if they do not want the disputed amount taken. Any correction is applied as a credit. See "Disputing a charge".

## Questions to expect

- **"Can I choose the day autopay charges?"** No. It always charges on the due date.
- **"Will autopay pay old open invoices?"** Not ones already past their due date; those are paid manually.
