# Northwind Fiber frontend

Next.js (App Router) and TypeScript. The customer view (chat and voice) and the
operator console. Design tokens are in `src/app/globals.css`, shared components in
`src/components/ui/`, described in [docs/architecture.md](../docs/architecture.md#frontend). Setup, commands and configuration: [docs/development.md](../docs/development.md).

```
pnpm install --frozen-lockfile
pnpm dev          # http://localhost:3000
pnpm lint
pnpm typecheck
pnpm test
pnpm build
```
