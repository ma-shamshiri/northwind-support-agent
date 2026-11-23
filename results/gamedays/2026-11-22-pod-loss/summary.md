# Load test gameday-2026-11-22-pod-loss

Commit `83ca520`, overlay `local-loadtest`, stages [20] users, 600 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 20 | 2296 | 3.83 | 0 | 26 / 54 / 97 | 628 / 1158 / 4683 | 3099 / 5838 / 5987 | 4 | 4 |

Failed turns by outcome: none.
Bookings: 179, executed 179, other none; from the 'yes' turn's end to executed p50 20 ms, p95 46 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 20 | 3 | 104 | 201 | 25 | 1454 | 28 | 3451 | 3471 | 5 |

## Autoscaler

-      0 s: 2 replicas (CPU 1%)
-     55 s: 3 replicas (CPU 93%)
