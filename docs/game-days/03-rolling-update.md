# Game day 3: rolling update and rollback under load

Planned in [README.md](README.md#3-rolling-update-and-rollback) (committed in `83ca520`
before the run). Run 2026-11-23 13:26-13:37 UTC with
`evals/gameday/rolling-update.sh 2026-11-23-rolling-update`, on the `local-loadtest`
overlay with the API and worker images of `10ef4e5` (the checkpoint pool fix from game
day 1), under 20 simulated customers in scripted demo mode ($0). Evidence:
[results/gamedays/2026-11-23-rolling-update/](../../results/gamedays/2026-11-23-rolling-update/)
(timeline, `rollout.txt`, the load test's turn log and summary, `integrity.json`,
dashboard screenshots in local time, UTC-5).

## Timeline (UTC)

| Time | Action | Observed |
|---|---|---|
| 13:26:04 | Load started, 20 customers for 8 minutes | Steady state; the autoscaler at 2 replicas, then 3 |
| 13:27:04 | `kubectl rollout restart deployment/api deployment/worker` | New pods start one at a time (`maxSurge: 1`, `maxUnavailable: 0`); each old pod leaves the Service and drains |
| 13:27:17 | `rollout status` reports both complete | By 13:27:34 every API pod and the worker are new (`api-65c66cfb9f-*`, revision 8) |
| 13:29:17 | `kubectl rollout undo deployment/api` | Back to revision 7's template as revision 9 (`api-8469b44586-*`), the same way |
| 13:29:31 | Undo complete | |
| 13:34:04 | Load finished | |
| 13:37 | Integrity check | Passed. The script's last steps (the 60 s wait, the check) were run by hand: its file was edited while it ran (see the note below) |

## Results against the hypothesis

| Expected | Observed |
|---|---|
| No turn fails or stays incomplete | Yes: 1,894 turns done by the client, none failed; 1,914 turns completed on the server, none failed, none running |
| Resumed streams and takeovers allowed | None were needed: 0 turns taken over, 0 streams resumed, 0 messages refused. Every old pod finished its turns (3-6 s each) within its 10 s and 20 s windows, so no lease had to be released |
| The integrity check passes | Yes: 143 executed requests, exactly 143 bookings, every key recorded. One request still proposed: offered as the load ended, never confirmed |
| `rollout history` shows the restart and the undo | Yes (`rollout.txt`): revisions 1-7 before; after, 8 (the restart) and 9 (the undo, which renumbers revision 7) |

Client view (`summary.md`): 3.95 turns/s, p95 time to `turn.started` 47 ms, p95 time
to first reply text 1.04 s, 142 bookings all executed (p95 37 ms from the confirming
turn's end). No request failed at all (`locust_failures.csv` is empty).

## Findings

1. **The drain works as designed.** Compared with the crash in game day 1, where
   takeovers took 16-25 s and some messages got 502, a rollout was invisible to the
   customers: the pod leaves the Service before it stops, and the turns it is running
   are short enough to finish in the grace period.
2. **The undo restored the template, not older code.** All images are tagged `local`,
   so revisions 7, 8 and 9 ran the same image; the undo exercised the rollback
   mechanism, not a code rollback. `docs/operations.md` says how to roll back code
   locally, and the cloud plan uses a tag per release (ADR 0010).
3. **`kubectl rollout undo` leaves the last-applied configuration behind.** kubectl
   warned that the Deployment's `last-applied-configuration` annotation is not
   updated by an undo, so the next `deploy.sh` merges against the old one. Harmless
   here (only the restart annotation differed); in practice an undo is followed by a
   commit that matches the repository to what runs, then a normal deploy. Added to the
   runbook.
4. **Long turns were not tested.** With the scripted model a turn lasts 3-6 s, well
   inside the 20 s window. A real model's turns (p95 7.55 s to first text in
   milestone E) are usually within it, but a turn still running about 30 s after its
   pod began to stop would be stopped and taken over by another pod; that path was shown by game day 1, not here.

## Note on the run

While the run was in its last minute, the script's file was edited (the cleanup trap
below was being added to all game-day scripts). Bash reads a script as it runs, so the
remaining steps would have been read from the edited file. The script was stopped
after the load had finished and its files were moved; the remaining wait, the
integrity check and the pod listing were run by hand, as recorded in the timeline.
Since then every game-day script clears faults, restores the kill switch and stops
its load on any exit (`evals/gameday/lib.sh`).
