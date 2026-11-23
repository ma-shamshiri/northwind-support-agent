# Game day 1: API pods killed mid-conversation

Planned in [README.md](README.md#1-api-pods-killed-mid-conversation) (committed in
`83ca520` before the runs). Two rounds on the `local-loadtest` overlay at commit
`83ca520`, each under 20 simulated customers for 10 minutes in scripted demo mode ($0),
with 4 s of latency injected on `appointments.book` so that bookings were in flight
when a pod died. Dashboards show local time (UTC-5).

| Round | Command | Evidence |
|---|---|---|
| 1, forced delete | `evals/gameday/pod-loss.sh 2026-11-22-pod-loss delete` (2026-11-23 00:07-00:20 UTC) | [results/gamedays/2026-11-22-pod-loss/](../../results/gamedays/2026-11-22-pod-loss/) |
| 2, SIGKILL | `evals/gameday/pod-loss.sh 2026-11-23-pod-crash sigkill` (00:35-00:47 UTC; finished by hand at 13:18) | [results/gamedays/2026-11-23-pod-crash/](../../results/gamedays/2026-11-23-pod-crash/) |

## Round 1: forced delete, which turned out not to be a crash

`kubectl delete pod --grace-period=0 --force`, as planned, on a different pod every
60 s, 6 times (00:08:51-00:13:52). The pod leaves the Service at once, but the kubelet
still stops the container with its minimum grace period of about 2 s, sending SIGTERM
first: the API's shutdown path ran, so this round tested a fast shutdown, not a crash.

Result: 2,296 turns done, none failed; 4 turns taken over and resumed by their
clients, none of them a booking; 179 bookings, all executed. Integrity check passed:
181 executed requests, exactly 181 bookings, all 2,312 turns completed. The plan's
expectation of a booking taken over was not met, so a second round sent a real crash.

## Round 2: SIGKILL

`pod-loss.sh` in `sigkill` mode sends SIGKILL to the API process from the node
(`crictl inspect` for its PID, then `kill -9`): no SIGTERM, no preStop, no lease
released; Kubernetes restarts the container in the same pod.

### Timeline (UTC)

| Time | Action | Observed |
|---|---|---|
| 00:35:43 | Load started, 20 customers | Steady state |
| 00:36:43 | 4 s latency on `appointments.book` | Bookings take 4 s in the backoffice |
| 00:37:14 | Kill 1: SIGKILL to `api-...-l82fp` | Its turns stop; their leases expire after 15 s; at 00:37:29-30 the other pods (readers) and the worker's sweeper take over 4 turns as attempt 2. Two of them were bookings whose request was in flight: the backoffice committed them at 00:37:14.9 and 00:37:17.9, after the process had died; attempt 2 resent them with the same idempotency key at 00:37:34 and got the stored result |
| 00:37:30 | | One taken-over turn **failed** in the worker: `AdminShutdown` on its first checkpoint query (see finding 1) |
| 00:38:14, 00:39:14, 00:40:15, 00:41:15 | Kills 2-5, all on the same pod | 3 to 6 turns taken over after each kill, about 15-20 s later; bookings among them: 2 after kill 2, 1 after kill 3, 1 after kill 5 |
| 00:42:15 | Kill 6 not made | The script picked the same pod again; its container was in Kubernetes' restart back-off (CrashLoopBackOff) after five kills, so there was no process to kill and the script stopped with an error before clearing the fault (finding 3) |
| 00:43:00 | | `l82fp`'s container back after the back-off |
| 00:45:43 | Load finished | |
| 13:18 | Fault cleared, integrity check run by hand | The laptop slept overnight; nothing else used the cluster in between. Passed |

### Results against the hypothesis

| Expected | Observed |
|---|---|
| Turns of the dead pod taken over within the lease plus the sweeper interval | Yes: 22 turns taken over as attempt 2; 21 finished 16-25 s after they started (lease 15 s, then the reply), one 49 s |
| Clients resume and receive `turn.restarted` and the complete reply | Yes for 18 turns the client was watching (`restarted` and `resumed` in its log); the other 4 had no client attached when they were taken over |
| No turn fails because of a kill | **No: 1 of 22** taken-over turns failed (finding 1). The client also saw 3 turns fail with 502 from the ingress: the message was sent to the dead pod before it left the Service. In all 3 the message was not stored (verified in the database); a resend with the same `client_message_id` is safe either way |
| A booking cut off during execution is resent with the same key and booked once | Yes: 6 booking confirmations were taken over; in 5 the backoffice committed the booking after the API process had died (4 s fault), and the request was marked executed by attempt 2; in the sixth the request was recorded as executed just before the kill and only the reply was taken over. Each account holds exactly one booking |
| The integrity check passes | Yes: 193 executed requests, exactly 193 bookings, every key recorded; 2,224 turns completed, 1 failed, none running, 22 taken over. One request expired: proposed at 00:45:42, as the load stopped, and never confirmed |

Client view (`summary.md`): 2,203 turns done, 3 failed (`http_502`), 18 restarted and
resumed; 192 bookings, all executed. p99 time to `turn.completed` 6.1 s; the slowest
turns, the ones taken over, up to 25 s.

### Findings

1. **A taken-over turn failed on a stale database connection (fixed).** The worker's
   checkpoint pool (psycopg_pool) handed out a connection that Postgres had closed when
   it was recreated at 00:05:56, half an hour earlier; the worker had been running
   since 23:40 and uses that pool only to take turns over. The SQLAlchemy engines test
   connections before use (`pool_pre_ping`); the checkpoint pool did not. Fixed in
   `10ef4e5` (`check=AsyncConnectionPool.check_connection`), with an integration test
   that terminates a pooled connection's server process and failed before the fix
   with the same `AdminShutdown`. Deployed to the cluster before game day 3.
2. **Messages sent in the seconds after a crash get 502.** Until the kubelet sees the
   container die and the pod leaves the Service, Traefik keeps sending requests to it,
   and it does not retry a POST, rightly. In the 3 cases the message was never stored.
   Resending is safe in any case: the API deduplicates messages on the client's
   `client_message_id` (milestone M2), so a resend of a message that was stored returns
   the stored one. The load client resends only on 503 and 409 and treated the 502 as
   final; a client should treat a 502 or 504 from the ingress the same way. Recorded in
   the plan's known gaps. One more 502 at 00:43:01 came as `l82fp`'s container returned
   after its back-off; its cause was not established (the pod's events had expired by
   the morning).
3. **The script killed the same pod five times.** It took the first API pod in the
   list each time; the fifth restart left the container in CrashLoopBackOff and the
   sixth kill had nothing to kill. The script now picks a pod whose container is
   running and that was not hit last time. The run is recorded as it happened: 5
   kills, not 6, all on one pod while the other two served.
4. **Only a real crash tests the takeover.** A forced delete still sends SIGTERM and
   lets the graceful shutdown run (round 1). Crash tests use SIGKILL.

5. **The fault stayed set overnight.** The script exited on the failed kill before its
   clear step; the fault fired 182 times, all during the run (the load was the only
   user). Fixed: every game-day script now cleans up on any exit, through a shell trap
   (`evals/gameday/lib.sh`): load stopped, faults cleared, kill switch restored,
   partial results kept. Tested by interrupting game day 2 twice.
