# Timeline (UTC), game day 2026-11-26-rolling-update

- 13:13:40 load started: 20 customers for 480 s (evals/load/run.sh)
- 13:14:42 rolling update to 49484fc14715: kubectl set image deployment/api deployment/worker
deployment.apps/api image updated
deployment.apps/worker image updated
- 13:14:56 rolling update complete
- 13:16:56 rollback: kubectl rollout undo deployment/api deployment/worker
deployment.apps/api rolled back
deployment.apps/worker rolled back
- 13:17:09 rollback complete
- 13:23:43 load finished
- 13:24:43 integrity check since 2026-11-26T13:13:39Z
- 13:24:44 integrity check passed
- 13:24:44 cleanup: faults cleared
