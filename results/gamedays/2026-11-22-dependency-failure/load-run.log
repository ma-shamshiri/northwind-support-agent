# Load test gameday-2026-11-22-dependency-failure

Commit `83ca520`, overlay `local-loadtest`, stages [20] users, 720 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 20 | 2382 | 3.31 | 173 | 26 / 42 / 98 | 596 / 995 / 1091 | 2955 / 5351 / 5545 | 0 | 0 |

Failed turns by outcome: {'failed': 4, 'http_429': 5, 'retries_exhausted': 164}.
Bookings: 181, executed 151, other {'unknown': 30}; from the 'yes' turn's end to executed p50 19 ms, p95 30 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 20 | 3 | 77 | 226 | 28 | 1431 | 19 | 3501 | 3979 | 6 |

## Autoscaler

-      0 s: 3 replicas (CPU 1%)
