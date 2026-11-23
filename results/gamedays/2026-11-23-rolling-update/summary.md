# Load test gameday-2026-11-23-rolling-update

Commit `10ef4e5`, overlay `local-loadtest`, stages [20] users, 480 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 20 | 1894 | 3.95 | 0 | 25 / 47 / 84 | 636 / 1037 / 1124 | 3050 / 5410 / 5528 | 0 | 0 |

Failed turns by outcome: none.
Bookings: 142, executed 142, other none; from the 'yes' turn's end to executed p50 21 ms, p95 37 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 20 | 3 | 102 | 187 | 27 | 1432 | 16 | 3681 | 5278 | 7 |

## Autoscaler

-      0 s: 2 replicas (CPU 2%)
-     65 s: 3 replicas (CPU 102%)
