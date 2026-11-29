import { defineConfig, devices } from "@playwright/test";

import { API, APP, CLUSTER } from "./e2e/target";

/**
 * The end-to-end test: a real browser against the local stack in scripted demo mode.
 *
 * Runs locally only (docs/development.md). Needs Compose (Postgres, Redis), both
 * databases migrated, the checkpoint tables and an ingested knowledge base
 * (`northwind-knowledge ingest --provider fake` is enough: demo mode uses keyword
 * search). The servers below are started if they are not already running.
 *
 * Browser: the installed Google Chrome by default, so nothing is downloaded. Set
 * PLAYWRIGHT_CHANNEL=chromium after `pnpm exec playwright install chromium` to use
 * Playwright's own build instead.
 *
 * Each test runs on a desktop and on a phone-sized touch screen.
 *
 * With E2E_TARGET=cluster it runs against the local Kubernetes cluster instead, which
 * must already be deployed (deploy/k8s/deploy.sh); no server is started. Only the tests
 * tagged @cluster run there, on the desktop: the cluster keeps its rate limits, which
 * allow a burst of five demo sessions.
 */

export default defineConfig({
  testDir: "./e2e",
  fullyParallel: false,
  workers: 1,
  retries: 0,
  timeout: 60_000,
  reporter: [["list"]],
  use: {
    baseURL: APP,
    channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome",
    trace: "retain-on-failure",
  },
  projects: [
    { name: "desktop", use: { ...devices["Desktop Chrome"], viewport: { width: 1280, height: 860 } } },
    ...(CLUSTER
      ? []
      : [
          {
            name: "mobile",
            use: {
              ...devices["Desktop Chrome"],
              viewport: { width: 390, height: 844 },
              isMobile: true,
              hasTouch: true,
            },
          },
        ]),
  ],
  ...(CLUSTER ? { grep: /@cluster/ } : {}),
  // Started only for the local target; the cluster is deployed beforehand.
  webServer: CLUSTER ? [] : [
    {
      command: "uv run uvicorn --factory northwind_backoffice.main:create_app --port 8001",
      cwd: "..",
      url: "http://127.0.0.1:8001/healthz",
      reuseExistingServer: true,
      timeout: 60_000,
    },
    {
      command: "uv run uvicorn --factory northwind_api.main:create_app --port 8000",
      cwd: "..",
      url: `${API}/readyz`,
      reuseExistingServer: true,
      timeout: 60_000,
      // Overrides .env for this process only: canned replies, no OpenAI calls.
      env: {
        AGENT_SCRIPTED_DEMO: "true",
        // The tests start more demo sessions than one visitor may.
        RATE_LIMITS_ENABLED: "false",
        CORS_ALLOWED_ORIGINS: JSON.stringify([APP]),
      },
    },
    {
      command: "pnpm build && pnpm start --port 3000",
      url: APP,
      reuseExistingServer: true,
      timeout: 180_000,
      env: { NEXT_PUBLIC_API_URL: API, NEXT_TELEMETRY_DISABLED: "1" },
    },
  ],
});
