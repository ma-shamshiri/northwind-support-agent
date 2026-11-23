# Load test 2026-11-22-capacity

Commit `f2f4b8f`, overlay `local-loadtest`, stages [5, 10, 20, 40, 80] users, 180 s each.
Times are from sending a message, measured by the client on the same laptop.

## Turns per stage

| Users | Turns done | Turns/s | Failed | started p50 / p95 / p99 ms | first text p50 / p95 / p99 ms | completed p50 / p95 / p99 ms | Restarted | Resumed |
|---|---|---|---|---|---|---|---|---|
| 5 | 181 | 1.01 | 0 | 30 / 45 / 122 | 626 / 1004 / 1026 | 3028 / 4155 / 5420 | 0 | 0 |
| 10 | 351 | 1.95 | 0 | 28 / 47 / 59 | 619 / 963 / 1032 | 3637 / 5376 / 5413 | 0 | 0 |
| 20 | 721 | 4.01 | 0 | 25 / 44 / 68 | 618 / 971 / 1039 | 3010 / 5362 / 5479 | 0 | 0 |
| 40 | 1428 | 7.93 | 0 | 24 / 48 / 96 | 622 / 1000 / 1120 | 3010 / 5404 / 5547 | 0 | 0 |
| 80 | 2006 | 11.14 | 0 | 49 / 121 / 253 | 1753 / 5190 / 6539 | 4935 / 8818 / 10405 | 0 | 0 |

Failed turns by outcome: none.
Bookings: 373, executed 373, other none; from the 'yes' turn's end to executed p50 22 ms, p95 56 ms.

## Cluster per stage (maximum over the stage's samples)

| Users | API replicas | API CPU % of request | API memory MiB (largest pod) | Postgres connections | Redis ops/s | Open streams | Node memory MiB | Laptop free MiB (min) | Laptop load 1m |
|---|---|---|---|---|---|---|---|---|---|
| 5 | 3 | 78 | 173 | 23 | 353 | 6 | 3315 | 4675 | 4 |
| 10 | 3 | 96 | 179 | 24 | 690 | 10 | 3322 | 4475 | 5 |
| 20 | 3 | 154 | 189 | 24 | 1193 | 16 | 3257 | 4513 | 4 |
| 40 | 3 | 236 | 206 | 25 | 2221 | 32 | 3412 | 4681 | 4 |
| 80 | 3 | 392 | 232 | 29 | 3382 | 67 | 3453 | 3655 | 9 |

## Autoscaler

-      0 s: 2 replicas (CPU 2%)
-    110 s: 3 replicas (CPU 74%)
