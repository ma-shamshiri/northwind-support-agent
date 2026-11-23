# Timeline (UTC), game day 2026-11-23-rolling-update

- 13:26:04 load started: 20 customers for 480 s (evals/load/run.sh)
- 13:27:04 rolling update: kubectl rollout restart deployment/api deployment/worker
deployment.apps/api restarted
deployment.apps/worker restarted
- 13:27:17 rolling update complete
- 13:29:17 rollback: kubectl rollout undo deployment/api
deployment.apps/api rolled back
- 13:29:31 rollback complete
- 13:36:04 load finished
- 13:36:43 the script was stopped here (its file was edited while it ran); the remaining steps were run by hand
- 13:36:43 integrity check since 2026-11-23T13:26:00Z
- 13:36:44 integrity check passed
