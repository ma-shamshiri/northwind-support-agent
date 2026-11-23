// Screenshots of the Grafana dashboards for a time window, for load-test and game-day
// write-ups. Uses the Playwright of the end-to-end test and the installed Chrome.
//
//   node scripts/grafana-screenshots.mjs <out dir> <from ISO time> <to ISO time> [prefix]
//
// Grafana in the local cluster (grafana.northwind.localhost:8080, anonymous, loopback
// only). Read only: it opens the dashboards and saves what they show.
import { mkdirSync } from "node:fs";
import path from "node:path";

import { chromium } from "@playwright/test";

const GRAFANA = "http://grafana.northwind.localhost:8080";
const DASHBOARDS = { "agent-turns": "nw-agent", reliability: "nw-reliability", services: "nw-services" };

const [outDir, from, to, prefix = ""] = process.argv.slice(2);
if (!outDir || !from || !to) {
  console.error("usage: node scripts/grafana-screenshots.mjs <out dir> <from ISO> <to ISO> [prefix]");
  process.exit(2);
}
mkdirSync(outDir, { recursive: true });

const browser = await chromium.launch({ channel: process.env.PLAYWRIGHT_CHANNEL ?? "chrome" });
// Tall enough for a whole dashboard: Grafana loads only the panels in the viewport.
const page = await browser.newPage({ viewport: { width: 1600, height: 3200 } });
for (const [name, uid] of Object.entries(DASHBOARDS)) {
  const url = `${GRAFANA}/d/${uid}?from=${Date.parse(from)}&to=${Date.parse(to)}&kiosk`;
  await page.goto(url, { waitUntil: "networkidle" });
  // Panels render after their queries return.
  await page.waitForTimeout(10_000);
  const file = path.join(outDir, `${prefix}${name}.png`);
  await page.screenshot({ path: file, fullPage: true });
  console.log(file);
}
await browser.close();
