# Game day 2: a dependency failure under load

Planned in [README.md](README.md#2-a-dependency-failure-under-load) (committed in
`83ca520` before the run). Run 2026-11-23 00:20-00:36 UTC with
`evals/gameday/dependency-failure.sh 2026-11-22-dependency-failure`, on the
`local-loadtest` overlay at commit `83ca520`, under 20 simulated customers in scripted
demo mode ($0). Evidence: [results/gamedays/2026-11-22-dependency-failure/](../../results/gamedays/2026-11-22-dependency-failure/)
(timeline, the load test's turn log and summary, `integrity.json`, dashboard
screenshots; the dashboards show local time, UTC-5).

## Timeline (UTC)

| Time | Action | Observed |
|---|---|---|
| 00:20:35 | Load started, 20 customers | Steady state: 232 turns in the first minute, none failed |
| 00:21:35 | Backoffice down: every agent route answers an error (`faults.sh set backoffice-down`) | Turns complete with the "account systems unavailable, case recorded" reply; 9 retries, then the breakers open (state 2 on the reliability dashboard); `CircuitBreakerOpen` and `DegradedModeActive` fire |
| 00:23:35 | Faults cleared | A probe closes each breaker; tool results return to `ok` |
| 00:25:36 | Redis restart (`kubectl delete pod redis-0`) | The container is up again at 00:25:38. 4 turns end refused (`spending_paused`): the kill switch failing closed while it cannot read its counter. One API readiness probe fails; no pod leaves the Service |
| 00:27:36 | Kill switch: `northwind-api spending pause` | New messages refused with 503; `KillSwitchRefusing` fires |
| 00:28:39 | `spending resume` | Turns accepted again within seconds |
| 00:34:35 | Load finished | |
| 00:35:36 | Integrity check | Passed |

## Results against the hypothesis

| Expected | Observed |
|---|---|
| Backoffice down: retries, then breakers open after 5 failures; turns still complete, with the unavailable reply | Yes. All 355 turns in the two minutes completed; 9 retries, 213 calls refused by an open breaker, 215 `backoffice_unavailable` degraded events; 18 breaker transitions over the API and worker processes. The 30 booking conversations in this window ended without a request, because no slots could be offered |
| Backoffice down: new demo sessions cannot be provisioned | **No, and the plan was wrong**: all 971 sessions of the run were created. Sandbox provisioning uses the backoffice's admin routes, which fault injection never targets (`faults.py`), so this fault cannot show it |
| Backoffice back: a probe closes the breaker | Yes, the breaker state returns to 0 within the 30 s open time |
| Redis restart: the kill switch fails closed, rate limits fail open | Yes for the kill switch: 4 turns that reached their spending check during the restart ended refused, and messages were refused with 503 (the client resent them successfully). Rate limits did not need to fail open: Redis was away about 2 s, too short for the `rate_limit_store_unavailable` and `stream_postgres_fallback` modes to occur (both 0) |
| Redis restart: readiness takes API pods out of service after about 15 s | Not reached: one failed readiness probe (00:25:36), not three, so no API pod left the Service. A restart longer than about 15 s would remove all of them at once; that stays a risk, untested |
| Kill switch pause: new turns refused at once with a clear error; resume lets them through | Yes. 161 messages were refused during the minute (the client gave up after 5 attempts each); 660 kill-switch refusals in all, counting the Redis restart and every retry. Within seconds of `resume`, turns completed again |
| The integrity check passes | Yes: 154 executed requests and exactly 154 side effects, every key recorded, 2,400 turns completed, 4 failed (the refusals above), none running |

Client view (`summary.md`): 2,382 turns completed, 173 did not: 164 refused until the
client gave up (161 in the kill switch minute, 3 at its end), 5 answered 429 and 4
refused by the server (the Redis restart). Alerts that fired and cleared:
`CircuitBreakerOpen` (00:23:15-00:24:00), `DegradedModeActive` (00:22:30-00:31:00),
`KillSwitchRefusing` (00:28:30-00:33:45), and `ServerErrorRateHigh` once (00:33:30), the
503s of the kill switch counted as server errors.

## Follow-ups

1. **Refused messages use up the session's message allowance.** The API takes the
   per-session message token before it checks the kill switch, so a client resending
   refused messages ran into 429 after the pause (5 cases). Checking the kill switch
   first, or returning the token on refusal, would fix it. Recorded in the plan's known
   gaps.
2. **A long Redis outage takes the whole API out of service** through readiness, while
   most requests could still be served (reads, and turns refused with a clear message
   by the kill switch). Untested here; worth a readiness check that leaves Redis out
   (Redis as a degraded dependency, not a readiness condition). Recorded in the known
   gaps.
3. **The sandbox provisioning path has no fault injection.** A backoffice outage in
   production would also stop new demo sessions; a fault target for the provisioner
   routes would let a game day show it.
4. `ServerErrorRateHigh` counts the kill switch's intended 503s as server errors; the
   alert could exclude `kill_switch` refusals.
