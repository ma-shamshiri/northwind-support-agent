# Load test criteria (milestone F)

Written and committed before the recorded run, like the other pre-registered rules
(`evals/slo/criteria.md`, `evals/latency/criteria.md`). Pilot runs that only check the
tooling are allowed beforehand; their numbers are not reported or used.

## What it measures

Our own system's capacity and overhead in the local cluster: streams, the database,
Redis, the backoffice, the agent graph and its checkpoints, and the autoscaler. The API
runs in scripted demo mode (`deploy/k8s/overlays/local-loadtest`), so no model is
called, nothing is paid, and the model's latency (measured in milestone E, about 2.4 s
per call on 2026-11-16) is not part of any number here. Everything else in a turn is
real: tool calls to the backoffice, keyword retrieval in Postgres, checkpoint writes,
event buffers in Redis, the outbox.

The scripted model streams its reply in 4-character chunks 25 ms apart
(`northwind_api/demo.py`) to look like a model, so the time to `turn.completed` is
mostly that pause and is reported but not used for a target.

## Environment

- The laptop of milestone F: 12 logical CPUs (i7-1355U), 15 GiB RAM, k3d with one node
  capped at 5 GiB (`deploy/k8s/cluster.sh`). The load generator (Locust) runs on the
  same laptop and competes for its CPUs; the report states the laptop's load.
- The `local-loadtest` overlay: the `local` overlay with the per-address demo-session
  limit raised (every simulated customer comes from one address) and the voice worker
  scaled to zero (the load is text only). All other limits as deployed.
- The API autoscaler as deployed: 2 to 3 replicas, CPU at 70% of a 250m request.

## Load

`evals/load/run.sh <name>`: stages of 5, 10, 20, 40 and 80 simulated customers, 180 s
each (15 minutes), Locust adding 5 customers per second at a stage change. Each
customer has one conversation after another, 1 to 3 s apart, on a new demo session
each: 3 in 4 troubleshoot (three turns with tool calls), 1 in 4 book a technician visit
(three turns, the last a spoken-style "yes" that executes the booking). 1 s between a
reply and the next message.

## Recorded

Per turn (client): time to `turn.started`, to the first `reply.delta` ("first reply
text") and to `turn.completed`; the outcome; restarted and resumed streams. Per booking:
the time from the confirming turn's end to the request being executed. Every 5 s
(`evals/load/record.py`): API replicas and CPU against the autoscaler's target, every
pod's CPU and memory, Postgres client connections, Redis operations per second and
memory, open event streams, the node's memory, the laptop's free memory and load.
Dashboard screenshots after the run.

## Stop conditions

The run is stopped early, and the stage recorded as the limit, if a whole stage has
more than 5% failed turns, the laptop's free memory falls below 1 GiB, or a pod is
killed for memory (OOMKilled).

## Rules for the results

1. **Sustainable stage**: the highest stage in which (a) at most 1% of turns failed,
   (b) the p95 time to `turn.started` is at most 1 s, and (c) the laptop kept at least
   1 GiB free.
2. **Overhead targets** (decision 42 gains these; the 12 s real-model target stays as
   measured in E): at the sustainable stage, the p95 time to first reply text, rounded
   up to the next 0.5 s, becomes the target for our own overhead per turn, and the p95
   time to `turn.started`, rounded up to the next 0.25 s, the target for accepting a
   message. If the sustainable stage is below 10 customers, no target is set and the
   bottleneck is fixed first.
3. **First bottleneck**: the first resource, in stage order, to reach its limit while
   latency rises: API CPU (the autoscaler at 3 replicas and above its target), Postgres
   connections, Redis, another pod's CPU or memory, or the laptop (load above its 12
   CPUs). Stated with the samples that show it, or "none reached" if the last stage
   passes rule 1.
4. **Autoscaler**: whether and when it scaled (time from the stage change), and whether
   CPU tracked the load; the cloud design scales on open streams instead (ADR 0010).
5. **Resource requests** are revised from the peak memory and CPU per pod, with the
   numbers recorded next to them in the manifests.
