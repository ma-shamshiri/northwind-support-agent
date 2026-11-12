# SLO measurement: method and target rule (pre-registered)

Written on 2026-11-12 and committed before the measurement run. The targets are
derived from the run by the rule below, mechanically; a result the rule did not
foresee is reported as it is.

## What is measured

Two service-level indicators (SLIs), over the customer turns the API answers:

- **Turn success:** a turn that ends with the agent's reply, not the apology. Turns
  refused before they start (rate limit, token budget, kill switch) are not turns and
  are not counted.
- **Time to first token (TTFT):** from sending the message to receiving the first
  `reply.delta` event of the reply text, measured by the client (`evals/slo/measure.py`).
  This includes storing the message, a few milliseconds locally, so it is slightly
  longer than what the API records itself (`agent_time_to_first_token_seconds`, a
  histogram whose buckets are too coarse for a percentile of 20 values); the API's
  histogram is reported alongside.

## The run

- 20 turns with the default model (`gpt-6.1-sol`, reasoning effort low, prompt
  `system_v3`), real OpenAI calls, through the running API with the backoffice and the
  worker, on the local machine.
- 5 demo sessions, one per scenario `billing_question`, `evening_disconnects`,
  `area_outage`, `near_credit_limit`, `booked_visit`, with the same 4 messages each
  (`evals/slo/measure.py`): a plan question, a billing question, a connection question
  and a visit question. No message confirms an action, so nothing is changed.
- Estimated cost: about $0.40 (milestone A measured $0.0198 per turn). The API runs with
  `SPEND_DAILY_LIMIT_USD=1.00`, so its kill switch stops the run if spending passes $1.00.

## The target rule

- **TTFT:** the 95th-percentile target is the run's p95 (nearest-rank, client side),
  times 1.5, rounded up to the next whole second. The headroom covers what 20 turns on
  one machine cannot show: other networks, provider load, longer conversations.
- **Turn success:** the target is the highest of 99%, 95% and 90% that is not above the
  run's success rate. 20 turns cannot show anything finer than 5 points.
- **Window:** both objectives over 7 days. The alert rules use multi-window burn
  rates (1 hour and 5 minutes at 14.4 times the error budget, 6 hours and 30 minutes
  at 6 times), the usual pairing for a 7- or 30-day window.

These values are provisional: they are revisited with the load test in milestone F.
