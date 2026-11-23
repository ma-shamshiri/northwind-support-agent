# Load test gameday-2026-11-23-pod-crash

Commit `83ca520`, overlay `local-loadtest`, stages [20] users, 600 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 20 | 2203 | 3.67 | 3 | 26 / 52 / 88 | 631 / 4626 / 4713 | 3319 / 5905 / 6109 | 18 | 18 |

Failed turns by outcome: {'http_502': 3}.
Bookings: 192, executed 192, other none; from the 'yes' turn's end to executed p50 20 ms, p95 38 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 20 | 3 | 111 | 254 | 28 | 1363 | 40 | 3356 | 3602 | 5 |

## Autoscaler

-      0 s: 3 replicas (CPU 1%)
