# Northwind Fiber Support Agent

A production-style AI support agent for Northwind Fiber, a fictional regional internet provider. Customers use text chat or real-time voice to diagnose connectivity problems, answer account and billing questions, reschedule technician appointments, and request service credits or plan changes, with human approval for actions above policy limits. Operators review conversations and approve sensitive actions in a separate console. The company's business systems are a simulated backoffice service with idempotent write APIs and fault injection, so reliability can be tested honestly.

Status: in development. Milestone B (customer confirmations, operator approvals and the console) is complete; next is milestone C (evaluation harness).

![The customer chat: a streamed reply with its sources from the help center](docs/screenshots/chat-with-sources.png)

Scope, architecture, decisions and progress are tracked in [docs/implementation-plan.md](docs/implementation-plan.md).

## Development

Setup, checks and local infrastructure: [docs/development.md](docs/development.md).
