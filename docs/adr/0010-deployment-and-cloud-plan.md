# ADR 0010: Deployment and the cloud plan

- Status: Accepted (local deployment); Designed, not deployed (cloud)
- Date: 2026-11-23
- Decisions: 4 (database hosting), 5 (backend hosting), 22 (Postgres in the local
  cluster), 23 and 24 (deferred), 46 (k3d), 47 (Kustomize), 48 (Locust) in
  [implementation-plan.md](../implementation-plan.md). Builds on
  [ADR 0005](0005-streaming-and-turn-leases.md) (leases, graceful shutdown) and
  [ADR 0008](0008-observability-and-reliability.md) (telemetry, alerts).
- Evidence: [results/load/](../../results/load/README.md) (capacity, requests),
  [docs/game-days/](../game-days/) (pod loss, dependency failure, rolling update).

## Context

Milestone F was re-scoped on 2026-11-22: hosting costs $0, so Kubernetes runs on the
laptop and nothing is deployed to a cloud. The system still has to be deployable: the
same images and manifests, a cloud design a reviewer can check, and the risks of that
design written down before anyone pays for it.

## Decision

**Locally:** k3d (one k3s node in Docker, capped at 5 GiB), Kustomize base plus the
`local` and `local-loadtest` overlays, every port on loopback. Everything runs in the
cluster: Postgres with pgvector, Redis, the API (2-3 replicas), backoffice, worker,
frontend, LiveKit and the voice worker, and the observability stack. Deployment order is
fixed by `deploy/k8s/deploy.sh`: namespace, Secrets from `.env`
(`create_secrets.py`), data layer, the `migrate` Job, the `setup` Job, then the
applications.

**Cloud plan** (the `cloud` overlay, built and validated in CI, never applied):

| Part | Choice | Why |
|---|---|---|
| Kubernetes | DigitalOcean Kubernetes (DOKS), 2 Basic nodes of 4 GiB / 2 vCPU | Managed control plane at no cost; standard Kubernetes, so the manifests carry over |
| Postgres | Neon (pgvector), Free to start | No database to operate; branches for previews; see the idle risk below |
| Redis | In the cluster (StatefulSet, 512 MiB volume) | Small, and losing it is a tested degraded mode (game day 2) |
| Frontend | Vercel | Builds Next.js with the API address baked in at build time |
| Voice | LiveKit Cloud (decision 20) | No UDP ports to open on the cluster |
| Images | GHCR, tagged per release | Free for public images |
| TLS | cert-manager into the `northwind-tls` Secret | Standard; the Ingress already names the Secret |

What the overlay changes from the base: Postgres, the frontend and LiveKit are removed;
images come from GHCR with a release tag; scripted demo mode is off; the Ingress serves
only `api.` with TLS; the API autoscaler goes up to 6 replicas; three more network
policies allow Neon (port 5432 to public addresses), OpenAI for the setup Job's
embeddings, and LiveKit Cloud's media. Placeholders are marked `REPLACE`.

Not built in F, because nothing can verify them without an account: OpenTofu code, the
image push to GHCR, automatic deploys, the Vercel project and a public URL. They are
the first steps of a cloud deployment, in that order.

## Cost (list prices fetched 2026-11-23, USD, excluding taxes)

Sizing from the overlay's requests: 2,560 MiB and 1.7 CPU at the minimum of 2 API
replicas, 3,584 MiB and 3.7 CPU at the maximum of 6. Two 4 GiB nodes hold the minimum
with room for a rollout's extra pod; the nodes' allocatable memory (less than 4 GiB
after the system's reservation) must be checked at provisioning, and a third node
added if the autoscaler is to reach 6.

| Item | Monthly | Source |
|---|---|---|
| DOKS control plane | $0 (high availability: $40, not planned) | digitalocean.com/pricing/kubernetes |
| 2 Basic nodes, 4 GiB / 2 vCPU | 2 x $24 = $48 | digitalocean.com/pricing/droplets |
| Load balancer for the ingress | $12 | digitalocean.com/pricing/kubernetes |
| Redis volume, 1 GiB minimum | $0.10 | docs.digitalocean.com/products/volumes/details/pricing |
| Neon Free | $0 (100 CU-hours and 1 GB per project, scales to zero after 5 idle minutes, fixed on Free) | neon.com/pricing |
| Vercel Hobby | $0 (terms: "personal or non-commercial use" only) | vercel.com/pricing, vercel.com/legal/terms |
| GHCR | $0 (public images; storage and bandwidth currently free) | docs.github.com, GitHub Packages billing |
| LiveKit Cloud, OpenAI | Usage; bounded by the provider-side caps, not estimated here | |
| **Total fixed** | **about $60** | |

Neon Launch, if Free is not enough: $0.106 per CU-hour and $0.35 per GB-month, no
minimum.

## Risks and how the design answers them

1. **Neon never sleeps, and Free runs out.** Neon Free scales the compute to zero after
   5 idle minutes, and a suspended compute starts again on the next query in a few
   hundred milliseconds. The worker polls the outbox every second
   (`WORKER_RELAY_INTERVAL_SECONDS=1`), the turn sweeper every 30 s, and the expiry and
   retention jobs on their own intervals, so the compute is never idle for 5 minutes:
   it runs 24 hours a day, which is 24 CU-hours a day per CU of compute. At that rate
   the 100 CU-hours last about four days at 1 CU, longer at a smaller size; then the
   compute is suspended for the rest of the month and the whole service is down.
   Options, in order of preference:
   - Poll only while there is work: the relay backs off to minutes when the outbox is
     empty and is woken by the API through Redis when it writes a row; the periodic jobs
     move to a schedule measured in minutes. The compute can then sleep when nobody
     uses the demo. Needs a measurement on Neon before relying on it, because whether
     an idle open connection keeps the compute awake is not stated in Neon's docs; the
     pools would close idle connections.
   - Pay for Launch: about $19 a month at a constant 0.25 CU ($0.106 x 0.25 x 730 h;
     the smallest size Neon offers was not checked), no code change.
   - Postgres in the cluster on a block volume, as locally: no idle problem, but
     backups, upgrades and failover become ours.
2. **Autoscaling on CPU says little.** The load test showed CPU crossing the target at
   any load with streams mostly waiting on the model. In the cloud the API scales on
   open event streams per pod: the `api.streams.open` gauge (added in F) through
   Prometheus and KEDA's Prometheus scaler. A starting target of 20 streams per pod
   comes from the load test, where 67 open streams over 3 pods (about 22 each)
   saturated the API's CPU; the real target needs a load test with the real model.
3. **Client addresses behind the load balancer.** Rate limits are per client address.
   Behind DigitalOcean's load balancer the ingress sees the balancer's address unless
   the Service uses `externalTrafficPolicy: Local` or the PROXY protocol is enabled on
   both the balancer and Traefik; one of the two is required, and
   `FORWARDED_ALLOW_IPS` stays limited to the pod network.
4. **One database role.** The application connects as the database owner, so it can
   run DDL. In the cloud the migration Job uses an owner role and the applications a
   role with data rights only. Not done locally, where one role keeps setup simple.
5. **Rollback restores code only with immutable tags.** The first game day 3, with
   every image tagged `local`, showed `kubectl rollout undo` restoring the pod template
   but not the code. Since 2026-11-26 local images are tagged with their commit
   (`cluster.sh images`, `deploy.sh`), and game day 3's rerun (2026-11-26) showed the
   undo returning every pod to the previous image, by digest. The cloud overlay uses one tag per release in the same
   way; images are never re-pushed under an existing tag.
6. **Secrets.** Locally `create_secrets.py` creates them from `.env`. In the cloud they
   are created once with `kubectl` from a password manager, or with the provider's
   secret store; never committed, never in images (scanned in CI).
7. **Free tiers change.** Every price above is dated; they are checked again before any
   account is created.

## Consequences

- Moving to the cloud is: create the accounts, fill in the `REPLACE` values, create the
  Secrets, push the images, `kustomize build deploy/k8s/overlays/cloud | kubectl
  apply -f -` after the Jobs, and deploy the frontend on Vercel. The manifests do not
  change.
- The game days and the load test ran against the local cluster only; their findings
  carry over (leases, idempotency, degraded modes), their numbers do not.
