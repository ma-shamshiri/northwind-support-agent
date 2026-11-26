# Game days

Rehearsed failures in the local cluster, each planned here before it was run and
written up afterwards in its own file: what was expected, what was done, what happened
(with a timeline, dashboard screenshots and the integrity check's output) and what
follows from it. All run under load from the load test (`evals/load/run.sh`) in scripted
demo mode, so they cost nothing.

| Exercise | Plan | Write-up |
|---|---|---|
| 1. API pods killed mid-conversation, including during a booking's execution | [below](#1-api-pods-killed-mid-conversation) | [01-api-pod-loss.md](01-api-pod-loss.md) |
| 2. Backoffice failure and a Redis restart under load | [below](#2-a-dependency-failure-under-load) | [02-dependency-failure.md](02-dependency-failure.md) |
| 3. Rolling update during active conversations, and a rollback | [below](#3-rolling-update-and-rollback) | [03-rolling-update.md](03-rolling-update.md) |

## Common to all three

- **Setup.** The cluster deployed with `deploy/k8s/deploy.sh local-loadtest` (scripted
  demo, the per-address session limit raised, backoffice fault injection on, voice
  scaled to zero). The API at 2 replicas (the autoscaler's minimum).
- **Load.** `evals/load/run.sh <name> 20 <seconds>`: a constant 20 simulated customers,
  a quarter of them booking a technician visit (a side effect), the rest troubleshooting.
  The client resumes broken streams with `Last-Event-ID` and resends refused messages
  with the same `client_message_id`, as the browser does.
- **Steady state** (checked in the first minute, before any fault): no failed turns,
  p95 time to `turn.started` under 1 s, every booking executed.
- **"Safe" means**, for every exercise: `evals/gameday/check_integrity.py --since <start>`
  passes, run once the load has stopped and every lease has run out. That is, no
  booking or credit happened twice (side effects per sandbox account equal its executed
  requests), none was claimed and not done, every executed request is in the
  backoffice's idempotency records, and no turn is left running. The exercise's own
  expectations below are checked from the load test's turn log and the dashboards.
- **Abort** (stop the fault, then the load, and record why) if the laptop's free memory
  falls below 1 GiB, a pod is killed for memory, or more than half of the turns fail
  for two minutes. Ctrl-C on the script is enough: since 2026-11-23 every game-day
  script cleans up on any exit, including errors and interruptions
  (`evals/gameday/lib.sh`): it stops the load, clears every fault, resumes the kill
  switch if the script paused it, keeps the partial results and records each step in
  the timeline. Tested by interrupting game day 2 with Ctrl-C during the backoffice
  fault and with SIGTERM during the kill switch. Added after game day 1's crash round
  left its fault set overnight.
- **Evidence** in `results/gamedays/<name>/`: the load test's files, the integrity
  check's JSON, the commands with their times (`timeline.md`), and dashboard
  screenshots (`frontend/scripts/grafana-screenshots.mjs`).

## 1. API pods killed mid-conversation

**Hypothesis.** When an API pod dies without warning, every turn it was running is
taken over by the other pod through the turn lease (ADR 0005): after at most the lease
(15 s) a reader or the worker's sweeper (every 30 s) takes it over as attempt 2, the
client's stream is resumed on the other pod with `Last-Event-ID` and receives
`turn.restarted` and then the complete reply. A booking whose execution was cut off is
resent with the same idempotency key, so the backoffice books it once.

**Steps.**
1. Start the load (20 customers, 10 minutes). Inject 4 s of latency on
   `appointments.book` (`evals/gameday/faults.sh set slow-bookings ...`), so that
   bookings are in flight long enough for a kill to land during their execution.
2. After the steady state, every 60 s for 6 minutes, force-delete one API pod
   (`kubectl delete pod <pod> --grace-period=0 --force`: a crash, not a shutdown),
   recording the time and pod. Kubernetes starts a replacement each time.
3. Clear the fault, let the load finish, wait 60 s, run the integrity check.

**Expected.**
- Turns: some show `restarted` and `resumed` in the turn log, none ends as failed or
  incomplete because of a kill.
- The integrity check passes; at least one booking request has a turn taken over.
- Dashboards: request errors at each kill, turn restarts, recovery within the lease
  plus the sweeper interval.

## 2. A dependency failure under load

**Hypothesis.** The degraded modes of milestone D behave as designed (ADR 0008).

- **Backoffice down.** Every backoffice call fails: the client retries twice, then each
  API process's circuit breaker opens after 5 failures (30 s, then one probe). Turns
  still complete, with the scripted reply that the account systems are unavailable and
  the case recorded (a handoff); new demo sessions cannot be provisioned. Once the fault
  is cleared, a probe closes the breaker and turns use the backoffice again.
- **Redis restarts.** Rate limits fail open and the spending kill switch fails closed:
  while Redis is unreachable, new turns are refused (503) and nothing is charged; event
  streams fall back to the stored messages; the outbox keeps its events in Postgres
  until the relay can publish them. Readiness (`/readyz`) checks Redis, so after three
  failed probes (about 15 s) API pods leave the Service. That is the risk to measure:
  whether a short Redis restart takes the whole API out of service.
- **Kill switch.** Pausing spending refuses new turns at once with a clear error;
  resuming lets them through again.

**Steps.**
1. Start the load (20 customers, 12 minutes). Steady state for 1 minute.
2. Backoffice down: `faults.sh set backoffice-down '{"target":"*","mode":"error","rate":1}'`
   for 2 minutes, then `faults.sh clear`. Wait 2 minutes.
3. Redis restart: `kubectl delete pod redis-0` (its volume keeps the data). Wait until
   it is ready again and 2 more minutes.
4. Kill switch: `northwind-api spending pause` in an API pod for 1 minute, then
   `spending resume`.
5. Let the load finish, wait 60 s, run the integrity check.

**Expected.**
- Dashboards: `circuit_breaker_transitions` to open and back to closed, `degraded_events`
  with `backoffice_unavailable`, `kill_switch_rejections` during the Redis restart and
  the pause, and the alerts `CircuitBreakerOpen`, `DegradedModeActive` and
  `KillSwitchRefusing` firing and clearing.
- Turn log: turns that complete with the unavailable reply while the backoffice is
  down; refused turns (HTTP 503) during the Redis restart and the pause, none
  afterwards.
- The integrity check passes.

## 3. Rolling update and rollback

**Hypothesis.** A rolling update of the API and the worker during active conversations
breaks no turn (ADR 0005, `deploy/k8s/base/api.yaml`). Each old pod leaves the Service
first (preStop, 5 s), finishes open responses for up to 10 s, gives running turns 20 s,
and releases the leases of any it stopped, so another pod takes them over at once. A
new pod is ready before an old one stops (`maxUnavailable: 0`). `kubectl rollout undo`
returns to the previous version the same way, and to the previous **image**.

**Steps.**
1. The cluster runs the images of one commit (`deploy/k8s/deploy.sh local-loadtest`);
   the images of a later commit are imported too (`deploy/k8s/cluster.sh images` at
   that commit). Start the load (20 customers, 8 minutes). Steady state for 1 minute.
2. `kubectl set image` of the API and the worker to the later commit's tag; wait for
   `rollout status`. Two minutes later, `kubectl rollout undo` of both (the rollback
   procedure of `docs/operations.md`); wait for it.
3. Record every API and worker pod's image tag and digest before, after the update and
   after the undo (`images.txt`).
4. Let the load finish, wait 60 s, run the integrity check.

`evals/gameday/rolling-update.sh <name> <new tag>` does all of it.

**Expected.**
- No turn fails or stays incomplete. Resumed streams and taken-over turns are allowed
  (the turn completes), refused messages that the client resent are allowed (503
  `shutting_down`).
- The integrity check passes.
- After the undo every pod runs the first commit's image, by digest.
- `kubectl rollout history` shows the update and the undo.

**First run (2026-11-23).** With every image tagged `local`, the update was a
`rollout restart` and the undo restored the pod template but not older code. Images
are tagged by commit since 2026-11-26, and the run was repeated as above.
