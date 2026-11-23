# Load test results

The capacity and overhead of our own system in the local cluster, under the rules
pre-registered in [evals/load/criteria.md](../../evals/load/criteria.md) (committed in
`f2f4b8f` before the run). Scripted demo mode: no model was called and nothing was paid,
so **model latency is not in any number here**; the real-model latency stays as measured
in milestone E ([results/latency](../latency/README.md)).

## Run 2026-11-22-capacity

- Command: `evals/load/run.sh 2026-11-22-capacity` (stages 5, 10, 20, 40 and 80
  simulated customers, 180 s each), 2026-11-22 23:44-00:01 UTC, at commit `f2f4b8f`, on
  the `local-loadtest` overlay (the per-address demo-session limit raised, the voice
  worker at zero replicas; all other limits as deployed).
- Laptop: 12 logical CPUs (i7-1355U), 15 GiB RAM; k3d, one node capped at 5 GiB. The
  Locust client ran on the same laptop.
- Raw files in [2026-11-22-capacity/](2026-11-22-capacity/): `run.json`, `turns.jsonl`
  (one line per turn and booking), `cluster.jsonl` (samples every 5 s), Locust's CSV
  files, `summary.md` (from `evals/load/report.py`), `integrity.json` and
  [dashboard screenshots](2026-11-22-capacity/screenshots/).

| Customers | Turns done | Turns/s | Failed | `turn.started` p50 / p95 ms | First reply text p50 / p95 ms | API CPU, busiest pod | Postgres connections | Laptop load (12 CPUs) |
|---|---|---|---|---|---|---|---|---|
| 5 | 181 | 1.01 | 0 | 30 / 45 | 626 / 1004 | 78% of 250m | 23 | 3.8 |
| 10 | 351 | 1.95 | 0 | 28 / 47 | 619 / 963 | 96% | 24 | 4.8 |
| 20 | 721 | 4.01 | 0 | 25 / 44 | 618 / 971 | 154% | 24 | 3.7 |
| 40 | 1428 | 7.93 | 0 | 24 / 48 | 622 / 1000 | 236% | 25 | 4.2 |
| 80 | 2006 | 11.14 | 0 | 49 / 121 | 1753 / 5190 | 392% (993m) | 29 | 9.0 |

4,687 turns, none failed; 373 bookings, all executed (p95 56 ms from the confirming
turn's end). The integrity check over the run (`evals/gameday/check_integrity.py
--since 2026-11-22T23:44:26Z`) passed: 381 executed requests and exactly 381 bookings in
the backoffice, every idempotency key recorded, all 4,764 turns completed, none taken
over. (The client logs 373 bookings: conversations still running at the end were not
logged by it.) A mutation check of the checker (one executed request marked failed)
made it report the booking as repeated and exit 1.

The time to `turn.completed` (p50 3.0-4.9 s) is mostly the scripted model's streaming
pause (4-character chunks 25 ms apart) and is not used for a target, as pre-registered.

## The rules applied

1. **Sustainable stage: 80 customers**, the last stage: 0 failed turns (at most 1%
   allowed), p95 time to `turn.started` 121 ms (at most 1 s), the laptop's free memory
   at least 3,655 MiB (at least 1 GiB). No stop condition was reached.
2. **Overhead targets** (decision 42): our own overhead per turn, p95 time to first
   reply text at the sustainable stage, 5,190 ms, rounded up to **5.5 s**; accepting a
   message, p95 time to `turn.started` 121 ms, rounded up to **0.25 s**. The rule takes
   the highest passing stage, which is also where latency had started to rise: at 40
   customers the same p95 was 1.0 s. Both are recorded; the target is the rule's.
3. **First bottleneck: API CPU.** At 80 customers every API pod ran at about one CPU
   (median 957m, maximum 993m): one uvicorn worker process per pod, so one core per
   pod is the ceiling, and the autoscaler had been at its maximum of 3 replicas since
   the first stage. The first reply text slowed (p95 1.0 s to 5.2 s) while nothing else
   was near a limit: Postgres at most 29 client connections and 733m, Redis 3,382
   operations/s and 32 MiB, the worker 21m, the laptop's load 9 of 12 CPUs.
4. **Autoscaler.** It scaled from 2 to 3 replicas 110 s into the first stage (5
   customers, 74% of the 250m request) and stayed at 3. CPU tracked the load closely
   (78% to 392% of the request), but with a 250m request the target is crossed by
   almost any load, so the 2-3 band says little; with streams mostly waiting, open
   streams per pod (up to 67 in all at 80 customers) are the better measure for the
   cloud (ADR 0010).
5. **Requests revised** from the peaks, with the numbers next to them in the
   manifests: API CPU 250m to 500m (about one core per pod at saturation, so the 70%
   target is reached before it); Postgres CPU 100m to 250m and memory 256 to 320 MiB
   (733m, 281 MiB); backoffice CPU 100m to 200m (376m); Redis CPU 50m to 100m (176m);
   Tempo memory 128 to 384 MiB, limit 512 to 768 MiB (370 MiB). Memory of the API
   (234 MiB) and the others stayed within their requests.

## What it means

- On this laptop the system served 80 simultaneous customers, 11 turns a second, with
  no failed turn, no lost or repeated booking, and acceptance under 0.25 s. The limit
  was the API's CPU at the replica cap, not the database, Redis or the event streams.
- Raising the cap (more replicas) or running more than one worker process per pod are
  the next levers; neither was needed for the demo. A model's own latency (seconds per
  call) would dominate every number here in a real deployment.
- The load client shared the laptop; at 80 customers the laptop's load was 9 of 12
  CPUs, so some of the latency at that stage may be the client's own.
