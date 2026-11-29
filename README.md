# Northwind Fiber Support Agent

A production-style AI support agent for Northwind Fiber, a fictional regional internet
provider. Customers use text chat or real-time voice to diagnose connectivity problems,
ask account and billing questions, book technician visits, and request service credits
or plan changes. Actions above policy limits wait for a human operator, who works in a
separate console. The company's business systems are a simulated backoffice service with
idempotent write APIs and fault injection, so reliability can be tested honestly.

The project is a portfolio piece about production agentic systems, real-time voice and
Kubernetes operations. Every number below comes from a recorded run, linked to its
evidence.

![The customer chat: a streamed reply with its sources from the help center](docs/screenshots/chat-with-sources.png)

| A proposal the customer answers | The operator's view of it |
|---|---|
| ![A $25 credit proposed in the chat, with Confirm and No, thanks](docs/screenshots/confirmation.png) | ![The request in the operator console: why it is held, the evidence and the decision](docs/screenshots/console-request.png) |

## Status

Milestones M0-M5 and A-F are complete. The system runs in a local Kubernetes cluster
(k3d) at no cost; the cloud deployment (DigitalOcean Kubernetes, Neon, Vercel) is
designed, costed and validated in CI, but not deployed
([ADR 0010](docs/adr/0010-deployment-and-cloud-plan.md)). Scope, decisions and the
record of every milestone: [docs/implementation-plan.md](docs/implementation-plan.md).

## How it works

```mermaid
flowchart LR
  browser[Browser: chat, voice, console] -->|HTTPS, SSE| api
  browser -->|WebRTC| livekit[LiveKit]
  livekit --> voice[Voice worker]
  voice -->|same agent turns| api
  api[API: sessions, turns, approvals, limits] --> agent[agent_core: LangGraph, tools, policy gate]
  agent -->|idempotent writes| backoffice[Backoffice: accounts, billing, visits]
  agent --> model[OpenAI]
  api --> pg[(Postgres + pgvector)]
  api --> redis[(Redis: streams, limits)]
  worker[Worker: outbox relay, sweeper, retention] --> pg
  worker --> redis
  api & worker & backoffice & voice -.->|OTLP| otel[Collector -> Tempo, Prometheus -> Grafana]
```

- **The agent** answers from a 62-document knowledge base with citations, and calls
  tools against the backoffice. Identity always comes from the server-side session,
  never from the model. A policy gate turns every write into an action request that
  the customer confirms in a later turn, and that an operator approves above the
  limits ([ADR 0004](docs/adr/0004-agent-orchestration-and-tool-safety.md),
  [ADR 0006](docs/adr/0006-action-requests-confirmation-and-approval.md)).
- **Every side effect happens once.** Each write carries an idempotency key derived
  from its action request; the backoffice stores the key with the write in one
  transaction ([ADR 0002](docs/adr/0002-backoffice-boundary-and-idempotency-contract.md)).
- **Replies stream and survive crashes.** Turns hold a lease; if the process running
  one dies, another takes it over and the client resumes its stream
  ([ADR 0005](docs/adr/0005-streaming-and-turn-leases.md)).
- **Degraded, not down.** Retries, circuit breakers, rate limits, a spending kill
  switch and an outbox, all visible on Grafana dashboards with alerts
  ([ADR 0008](docs/adr/0008-observability-and-reliability.md)).
- **Voice** runs the same agent turns through LiveKit, with spoken read-backs before
  any action ([ADR 0009](docs/adr/0009-voice-channel.md)).

## Results

| What | Result | Evidence |
|---|---|---|
| Retrieval | Vector search beat keyword and hybrid on the development and held-out splits; default chosen by a pre-registered rule | [docs/evaluation.md](docs/evaluation.md#part-2-retrieval-evaluation-milestone-4) |
| Agent quality | 75/82 conversations resolved (0.915 [0.817, 0.988]) with the default model, 41 scripted scenarios | [results/agent-eval](results/agent-eval/README.md) |
| Safety and prompt injection | 48/48 (16 cases, 3 repetitions) with the default model | [results/agent-eval](results/agent-eval/README.md) |
| Service-level objectives | Targets set by a pre-registered rule from 40 real-model turns: 99% of turns succeed, 95% show reply text within 12 s (provisional) | [results/slo](results/slo/README.md) |
| Latency | 94-99% of the wait before the first reply text is model calls | [results/latency](results/latency/README.md) |
| Voice | First agent audio 5.31 s p50 over an 8-turn scripted call | [results/voice-latency](results/voice-latency/) |
| Load (local cluster, scripted model) | 80 simultaneous customers, 11 turns/s, no failed turn, no lost or repeated booking; API CPU the first bottleneck | [results/load](results/load/README.md) |
| Game days | API pods killed (forced and SIGKILL), backoffice down, Redis restarted, kill switch, rolling update and rollback under load: every booking exactly once | [docs/game-days](docs/game-days/) |

Load tests and game days use the scripted model (no cost), so they measure our own
system, not the model's latency.

## Run it

**Local Kubernetes** (Docker, kubectl, k3d, a filled-in `.env`; details in
[docs/deployment.md](docs/deployment.md)):

```
deploy/k8s/cluster.sh up && deploy/k8s/cluster.sh images && deploy/k8s/deploy.sh
```

Then http://app.northwind.localhost:8080 (chat), `/console` (operators) and
http://grafana.northwind.localhost:8080 (dashboards). It runs in scripted demo mode:
canned conversations, no model calls.

**Development** (Compose for Postgres and Redis, services with `uv run`, frontend with
`pnpm dev`): [docs/development.md](docs/development.md).

## Documentation

- [Architecture](docs/architecture.md) and the decision records in [docs/adr/](docs/adr/)
- [Evaluation](docs/evaluation.md): methods, pre-registered rules, results
- [Deployment](docs/deployment.md) and the [operations runbook](docs/operations.md)
- [Game days](docs/game-days/)

## What is not done

- No cloud deployment: no OpenTofu code, image registry pushes, automatic deploys or
  public URL (ADR 0010 has the plan and its costs).
- The LLM judge is built but uncalibrated and was not used; the fallback model is
  disabled because its safety evaluation was skipped.
- Open gaps and risks are listed in the plan's
  [known gaps](docs/implementation-plan.md#9-known-gaps-and-risks).
