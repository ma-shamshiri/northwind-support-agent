---
id: proration
title: Proration after a plan change
category: billing
applies_to: [fiber-300, fiber-1000, fiber-2000]
status: current
last_reviewed: 2026-09-18
facts: [plan.fiber-300.name, plan.fiber-300.price, plan.fiber-1000.name, plan.fiber-1000.price, plan_change.cooldown]
other_amounts: ["$1.50", "$2.17", "$30.00", "$21.67", "$51.67"]
---

# Proration after a plan change

When a customer changes plan during a month, the invoice for that month charges each plan only for the days it was active. This is proration. It applies to upgrades and downgrades alike, because both take effect within an hour of the change.

## How the amount is calculated

1. **Daily rate** = the plan's monthly price divided by the number of days in that month. A 30-day month and a 31-day month give slightly different daily rates.
2. The old plan is charged for each day before the day of the change.
3. The new plan is charged from the day of the change, including that day, to the end of the month.
4. Each part is rounded to the nearest cent.

Each part appears as its own recurring line on the invoice issued on the next 1st, with the dates it covers. See "Reading your invoice".

## Worked example

A customer on Fiber 300 upgrades to Fiber 1 Gig on 21 September. September has 30 days.

- Fiber 300 daily rate: $45 divided by 30 days is $1.50.
- Days 1-20 on the old plan: 20 days at $1.50 is $30.00.
- Fiber 1 Gig daily rate: $65 divided by 30 days is about $2.17.
- Days 21-30 on the new plan: 10/30 of $65 is $21.67.
- September total for the plan: $30.00 + $21.67 = $51.67.

The invoice issued on 1 October shows two recurring lines, one for 1-20 September and one for 21-30 September. From October on, the customer pays the full new price each month.

Note that the second part is calculated from the monthly price (10/30 of the price) and then rounded, not from the rounded daily rate. Multiplying the rounded daily rate by the days can differ from the invoice by a cent or two; if a customer's own calculation is a few cents off, this is the reason.

## Explaining it to customers

Keep it short: "You paid the old price for the days before the upgrade and the new price from the day you upgraded. You'll see both on your next invoice." Offer the numbers if they ask.

Before an upgrade, you can estimate the month's charge for the customer using the steps above. Make clear it is an estimate until the invoice is issued.

## Edge cases

- **Change on the 1st:** the whole month is on the new plan; there is one recurring line.
- **Change on the last day of the month:** the new plan is charged for that one day.
- **Downgrade:** the same calculation, with the lower daily rate from the day of the change.
- **Two changes in one month:** not possible. The system allows one plan change per 30 days; see "Changing plans".
- **First month of service:** the first invoice already covers only the days from activation. A plan change in that month splits those days between the two plans in the same way.
- **Cancelling mid-month:** the final bill uses the same daily rate; see "Your final bill".

If an invoice does not match this calculation, check the change date in the plan history before recording a dispute.
