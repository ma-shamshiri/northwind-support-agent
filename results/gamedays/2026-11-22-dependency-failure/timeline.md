# Timeline (UTC), game day 2026-11-22-dependency-failure

- 00:20:35 load started: 20 customers for 720 s (evals/load/run.sh)
- 00:21:35 backoffice down: every agent route answers an error
200 {"target":"*","mode":"error","latency_ms":null,"status_code":503,"retry_after_seconds":null,"rate":1.0,"count":null,"seed":0,"name":"backoffice-down","remaining":null,"fired":0}
- 00:23:35 backoffice back: faults cleared
204
- 00:25:36 Redis restart: kubectl delete pod redis-0 (its volume keeps the data)
- 00:25:36 redis-0 ready again
- 00:27:36 kill switch: northwind-api spending pause
Spending paused: $0.0000 of $2.00 today (UTC).
- 00:28:39 kill switch: northwind-api spending resume
Spending running: $0.0000 of $2.00 today (UTC).
- 00:34:35 load finished
- 00:35:35 integrity check since 2026-11-23T00:20:35Z
- 00:35:36 integrity check passed
