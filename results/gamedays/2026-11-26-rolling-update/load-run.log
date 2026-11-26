# Load test gameday-2026-11-26-rolling-update

Commit `49484fc`, overlay `local-loadtest`, stages [20] users, 480 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 20 | 1942 | 4.05 | 0 | 24 / 41 / 62 | 622 / 1025 / 1097 | 2988 / 5360 / 5480 | 0 | 0 |

Failed turns by outcome: none.
Bookings: 172, executed 172, other none; from the 'yes' turn's end to executed p50 19 ms, p95 33 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 20 | 3 | 90 | 187 | 28 | 1471 | 17 | 3239 | 7501 | 6 |

## Autoscaler

-      0 s: 2 replicas (CPU 1%)
-     65 s: 3 replicas (CPU 85%)
