# Operations runbook

How to run, change, observe and repair the system in the local Kubernetes cluster.
Design and cloud plan: [ADR 0010](adr/0010-deployment-and-cloud-plan.md); first-time
setup: [deployment.md](deployment.md). Every command runs from the repository root
against the context `k3d-northwind`, namespace `northwind`
(`kubectl config set-context --current --namespace northwind` saves typing).

## Addresses (loopback only)

| What | Address |
|---|---|
| Customer chat | http://app.northwind.localhost:8080 |
| Operator console | http://app.northwind.localhost:8080/console |
| API | http://api.northwind.localhost:8080 (`/healthz`, `/readyz`) |
| Grafana (anonymous, read only) | http://grafana.northwind.localhost:8080 |
| LiveKit (voice) | ws://livekit.northwind.localhost:8080, media on 7881/tcp and 7882/udp |
| Kubernetes API | https://127.0.0.1:6550 |

`*.localhost` names resolve in browsers; for `curl` and scripts `/etc/hosts` needs
`127.0.0.1 app.northwind.localhost api.northwind.localhost grafana.northwind.localhost livekit.northwind.localhost`.

## Deploy and update

| Task | Command |
|---|---|
| Build the images and load them into the cluster | `deploy/k8s/cluster.sh images` (needs a clean working tree; tags every image with the commit) |
| Deploy, or roll out new images | `deploy/k8s/deploy.sh` (overlay `local`; `local-loadtest` for load tests): deploys the last tag built, or `IMAGE_TAG=<commit>` |
| Which commit runs | `kubectl -n northwind get deploy -o wide` (the image tag is the commit) |
| Watch a rollout | `kubectl -n northwind rollout status deployment/<name>` |
| Everything healthy? | `kubectl -n northwind get pods` (all `Running` and ready; `migrate` and `setup` `Completed`) |
| Network policies still right | `deploy/k8s/check-network-policies.sh` (38 checks, allowed and denied paths, including from another namespace) |

`deploy.sh` always runs the `migrate` Job (both Alembic upgrades and the checkpoint
tables) and the `setup` Job (knowledge base with fake embeddings, the operator account)
before any application, so a new image never meets an old schema. Both are safe to
repeat. A migration that fails stops the deploy with the Job's log; nothing else has
been changed at that point.

The API drains on rollout: preStop waits 5 s for the ingress to drop the pod, uvicorn
gives open responses 10 s, running turns get 20 s more and then release their leases
so another pod takes them over at once (grace period 45 s, `maxUnavailable: 0`).
Game day 3 ran this under load without a lost or repeated booking.

Temporary changes for a test (for example `kubectl -n northwind set env
deployment/api AGENT_SCRIPTED_DEMO=false` for a real-model check) survive `deploy.sh`:
`kubectl apply` keeps fields it did not set. Remove them by name
(`kubectl -n northwind set env deployment/api AGENT_SCRIPTED_DEMO-`) and check with
`kubectl -n northwind get deploy api -o jsonpath='{.spec.template.spec.containers[0].env}'`.

## Roll back

`kubectl -n northwind rollout undo deployment/<name>` returns to the previous pod
template, including its image; `rollout history` lists them. Every image is tagged with
the commit it was built from (since 2026-11-26), so an undo returns to the previous
commit's code (game day 3, 2026-11-26: every pod back on the previous image, by
digest, under load, with no failed turn). To go back further, or to roll
back everything at once, deploy an earlier commit's images:
`IMAGE_TAG=<commit> deploy/k8s/deploy.sh` (they must still be in the node; otherwise
check out that commit and run `cluster.sh images`). After an undo, `kubectl`
warns that the `last-applied-configuration` annotation was not updated: bring the
repository in line with what runs (revert the change), then deploy normally, so the
next `deploy.sh` does not merge against stale configuration (game day 3). A
schema migration is not undone by either: migrations are written to stay compatible
with the previous release, and `alembic downgrade` is a separate, deliberate step.

## Scale

The API's autoscaler keeps 2-3 replicas at 70% of its 500m CPU request (`kubectl -n
northwind get hpa`). At 80 simulated customers all 3 replicas ran at one core each,
the first bottleneck ([load test](../results/load/README.md)). Raising `maxReplicas` in
the overlay is the lever; the node's 5 GiB cap and the laptop are the limit.

## Secrets

`deploy.sh` runs `deploy/k8s/create_secrets.py`, which reads `.env` and applies one
Secret per service, printing names only. To rotate a value: change it in `.env`, run
`deploy.sh` again, then `rollout restart` the services that read it (pods read Secrets
at start). Never `kubectl get secret -o yaml` in a shared terminal.

## Dashboards

Grafana, folder Northwind:

- **Northwind: agent turns**: turns per minute by outcome, time to first token and
  turn duration, model calls, tokens and cost, tool calls and their p95.
- **Northwind: reliability**: circuit breaker state per dependency (0 closed, 1 half
  open, 2 open), retries, degraded events by mode, injected faults, rate-limit and
  kill-switch refusals, spending, the worker's outbox and dead letters.
- **Northwind: services**: requests per second, p95 latency and errors by route, the
  backoffice as the API sees it, action requests waiting.

Open event streams per pod (`api_streams_open`) are in Prometheus, not yet on a
dashboard.

Traces are in Tempo (Explore, data source Tempo); every log line carries its
`trace_id`.

## Alerts and what to do

Alerts are Prometheus rules (`deploy/observability/rules/`), visible in Grafana's
alert list. Each row: what it means, what to check, what to do.

| Alert | Meaning | Check | Action |
|---|---|---|---|
| `TurnSuccessBudgetBurningFast` / `Slowly` | Turns fail at over 14x / 6x the 1% error budget | Agent turns dashboard, outcome `failed`; API logs for `agent turn ... failed` | Find the failing dependency (model, backoffice, database) from the error; if it is the model provider, wait or switch model; if our code, roll back |
| `TimeToFirstTokenBudgetBurningFast` / `Slowly` | Over 72% / 30% of turns take more than 12 s to show text | Time to first token, model call p95 | Usually the model provider; check for an API CPU ceiling (`kubectl top pods`) |
| `ModelCallsFailing` | More than 3 failed model calls in 5 minutes | Model calls by outcome; API logs | Provider outage or quota: wait, or pause spending if calls are being retried at cost |
| `CircuitBreakerOpen` | A dependency's breaker open for 1 minute | Reliability dashboard; the dependency's pod and logs | Repair the dependency; the breaker closes itself after a successful probe. Turns meanwhile reply that the system is unavailable and record a case |
| `RetriesHigh` | More than 10 retries a minute to a dependency | Retries by dependency | A dependency degrading before its breaker opens: check its latency and errors |
| `DegradedModeActive` | A degraded mode was taken (Redis or backoffice unavailable, stream fallback, ...) | Degraded events by mode | Repair the named dependency; nothing to do in the API |
| `ServerErrorRateHigh` | Over 5% of a service's requests answer 5xx, for 5 minutes | Services dashboard, errors by route; logs | Note that the kill switch's 503s count here (game day 2); otherwise find the route and roll back if it came with a release |
| `SpendingNearDailyLimit` | Spending today at 80% of the daily limit | Cost panel | Decide: let the limit stop it, or `spending pause` now |
| `KillSwitchRefusing` | The kill switch refused model calls | `spending status` | Expected after a pause or at the limit; `spending resume` when intended. If Redis is down it fails closed: repair Redis |
| `OutboxBacklog` | An outbox event unpublished for over 60 s | Worker pod and logs; Redis | Restart the worker if it is stuck (`rollout restart deployment/worker`); events are kept and published after |
| `DeadLetters` | Events moved to the dead-letter stream | Worker logs for the event | Fix the cause; dead letters are kept in Redis for inspection |

## Common procedures

| Task | Command |
|---|---|
| Pause or resume model spending | `kubectl -n northwind exec deploy/api -- northwind-api spending pause` (`resume`, `status`) |
| Logs of a service | `kubectl -n northwind logs deploy/api --since=10m` (JSON, redacted) |
| A pod's restarts and events | `kubectl -n northwind describe pod <pod>` |
| Restart a stuck service | `kubectl -n northwind rollout restart deployment/<name>` |
| A shell in Postgres | `kubectl -n northwind exec -it postgres-0 -- sh -c 'psql -U "$POSTGRES_USER"'` |
| Reset the operator's password | edit `OPERATOR_PASSWORD` in `.env`, then `deploy/k8s/deploy.sh` (the `setup` Job replaces it) |
| Inject backoffice faults (load-test overlay only) | `evals/gameday/faults.sh set <name> '<json>'`, `list`, `clear` |
| Check no side effect was lost or repeated | `uv run python evals/gameday/check_integrity.py --since <ISO time>` |
| Stop or delete the cluster | `k3d cluster stop northwind` (keeps data), `deploy/k8s/cluster.sh down` (deletes everything) |

## Game days

The three rehearsals and what they found:
[pod loss](game-days/01-api-pod-loss.md), [dependency failure](game-days/02-dependency-failure.md),
[rolling update and rollback](game-days/03-rolling-update.md). The scripts in
`evals/gameday/` repeat them; each writes its evidence to `results/gamedays/<name>/`.
