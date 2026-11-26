# Deployment

The system runs in a local Kubernetes cluster (k3d) on one laptop, at no cost. The cloud
deployment is designed but not built ([ADR 0010](adr/0010-deployment-and-cloud-plan.md)).
Day-to-day operation: [operations.md](operations.md). Development without Kubernetes
(Compose and `uv run`): [development.md](development.md).

## Requirements

- Docker, and about 20 GB of free disk: measured on 2026-11-23, the images took about
  5 GB in Docker and the node's image store 12 GB (images are stored in both, and the
  node keeps earlier builds until its garbage collection runs).
- kubectl 1.36 and k3d 5.9, installed from their official releases and checked against
  the published sha256 sums.
- 5 GiB of memory for the cluster's node (a hard cap; the cluster's working set peaked
  at 3.4 GiB in the load test and game days).
- `.env` filled in from `.env.example`. The cluster reads the Postgres user, password
  and database, the database and Redis URLs (rewritten to the cluster's services), the
  backoffice tokens, the operator account, and the LiveKit key and secret. `OPENAI_API_KEY` is needed only for a real model or real speech; the
  local overlay runs in scripted demo mode.
- One line in `/etc/hosts`, for tools other than browsers:
  `127.0.0.1 app.northwind.localhost api.northwind.localhost grafana.northwind.localhost livekit.northwind.localhost`

Stop Compose first (`docker compose --profile observability --profile voice down`) to
free its memory; the cluster does not use it.

## First deployment

```
deploy/k8s/cluster.sh up        # the k3d cluster, ports on 127.0.0.1 only
deploy/k8s/cluster.sh images    # build the five images, tagged with the commit, into the node
deploy/k8s/deploy.sh            # Secrets from .env, data layer, migrations, apps
kubectl -n northwind get pods   # all Running and ready; migrate and setup Completed
```

Then open http://app.northwind.localhost:8080 (chat) and
http://app.northwind.localhost:8080/console (operator console, the account from
`OPERATOR_EMAIL` and `OPERATOR_PASSWORD`).

What runs: Postgres (pgvector) and Redis as StatefulSets; the API (2-3 replicas with
an autoscaler), backoffice, worker, frontend; LiveKit and the voice worker; the
OpenTelemetry collector, Tempo, Prometheus and Grafana. Pod Security "restricted" is
enforced on the namespace: every pod runs as non-root with a read-only root
filesystem and no capabilities. Network policies deny everything not explicitly
allowed (`deploy/k8s/check-network-policies.sh` shows it).

## Overlays

| Overlay | Use |
|---|---|
| `local` | The demo: scripted demo mode, browser-facing addresses on `*.northwind.localhost:8080` |
| `local-loadtest` | Load tests and game days: the per-address session limit raised (every simulated customer comes from one address), voice off, backoffice fault injection on |
| `cloud` | The cloud plan; built and validated in CI, never applied |

`deploy/k8s/deploy.sh local-loadtest` switches; `deploy/k8s/deploy.sh` switches back.

## Images

Five images, each multi-stage, pinned by digest, running as a non-root user, with no
package manager, compiler or secret in the final stage: `services/{api,backoffice,
worker,voice}/Dockerfile` (Python 3.12 slim, the uv-built virtual environment only) and
`frontend/Dockerfile` (distroless Node.js, the Next.js standalone output; the API's
browser-facing address is a build argument). CI builds all five and fails on a HIGH or
CRITICAL vulnerability with a fix available (Trivy), and validates both overlays'
manifests (kubeconform, Trivy's configuration checks).

## Cloud (designed, not deployed)

The steps, once there are accounts (ADR 0010 has the design, costs and risks):

1. Create the DOKS cluster, the Neon project (with pgvector) and the Vercel project;
   set billing alerts.
2. Push the images to GHCR with a release tag; fill in the `REPLACE` values in
   `deploy/k8s/overlays/cloud/`.
3. Create the Secrets from a password manager; install cert-manager for TLS.
4. Apply the overlay in `deploy.sh`'s order (namespace, Secrets, data layer, Jobs,
   applications).
5. Deploy the frontend on Vercel with `NEXT_PUBLIC_API_URL` set to the API's address.

OpenTofu code for step 1 is planned, not written: nothing could verify it without an
account.

## Tear down

`deploy/k8s/cluster.sh down` deletes the cluster and its data. `k3d cluster stop
northwind` and `k3d cluster start northwind` keep it.
