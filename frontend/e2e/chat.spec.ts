import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

/**
 * The main path: start a session, send a message, see the reply stream in with tool
 * activity and a citation. With SCREENSHOTS=1, also saves the README screenshots to
 * docs/screenshots/.
 */

const API = "http://127.0.0.1:8000";
const SCREENSHOTS = process.env.SCREENSHOTS === "1";
const SHOTS = path.join(__dirname, "..", "..", "docs", "screenshots");

async function shot(page: Page, name: string) {
  if (SCREENSHOTS) {
    await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: false });
  }
}

test.beforeAll(async ({ request }) => {
  // A real model here would cost money on every run: refuse to start without the
  // scripted demo mode.
  const config = await (await request.get(`${API}/v1/config`)).json();
  expect(config, "the API must run with AGENT_SCRIPTED_DEMO=true").toEqual({ scripted_demo: true });
});

test("a customer gets a streamed reply with tool activity and a citation", async ({ page }) => {
  await page.goto("/");
  await expect(page.getByRole("note")).toContainText("Scripted demo mode");
  await expect(page.getByText("Everything here is fictional")).toBeVisible();
  await page.getByLabel("My internet drops every evening").check();
  await shot(page, "landing");
  await page.getByRole("button", { name: "Start a chat" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  const input = page.getByLabel("Your message");
  await input.fill("My internet drops every evening, what's going on?");
  const stream = page.waitForResponse(
    (r) => r.request().method() === "POST" && r.url().endsWith("/messages"),
  );
  await input.press("Enter");

  // While the turn runs: the draft is visible, with text that grows as it streams.
  const draft = page.locator("[aria-busy=true]");
  await expect(draft).toBeVisible();
  await expect(draft.getByText("I checked your gateway")).toBeVisible();
  const early = (await draft.innerText()).length;
  await expect.poll(async () => (await draft.count()) === 0 || (await draft.innerText()).length > early).toBe(true);
  await shot(page, "streaming");

  // The stored reply replaces the draft.
  await expect(draft).toHaveCount(0, { timeout: 20_000 });
  // The demo's tools answer in milliseconds, too fast to catch the indicator on
  // screen; the stream the browser received shows the activity events arrived.
  const response = await stream;
  expect(response.headers()["content-type"]).toContain("text/event-stream");
  const body = await response.text();
  expect(body).toContain("event: tool.activity");
  expect(body).toContain('"label":"Searching our help articles"');
  expect(body).toContain('"label":"Checking your connection history"');
  expect(body.match(/event: reply\.delta/g)?.length ?? 0).toBeGreaterThan(20);
  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log.getByText(/between 19:00 and 23:00/)).toBeVisible();
  const sources = log.getByText(/sources? from the help center/);
  await expect(sources).toBeVisible();
  await sources.click();
  await expect(log.getByText("Disconnects at the same time every evening").first()).toBeVisible();
  await expect(input).toBeEnabled();
  await shot(page, "chat-with-sources");

  // A credit above the agent's limit goes to a colleague.
  await input.fill("Can I get a credit for all this trouble?");
  await input.press("Enter");
  await expect(log.getByText("A colleague needs to review this")).toBeVisible({ timeout: 20_000 });
  await shot(page, "colleague-review");

  // The same chat at phone width.
  if (SCREENSHOTS) {
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await shot(page, "phone");
  }

  // Tokens stay in sessionStorage, never localStorage.
  const local = await page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("northwind")));
  expect(local).toEqual([]);
});
