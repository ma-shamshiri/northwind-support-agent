import { execFileSync } from "node:child_process";
import { randomBytes } from "node:crypto";
import path from "node:path";

import { expect, test, type Page } from "@playwright/test";

/**
 * The main paths: start a session, send a message, see the reply stream in with tool
 * activity and a citation; and ask for a credit above the agent's limit, confirm it,
 * have an operator approve it in the console, and see it applied in the chat. With
 * SCREENSHOTS=1, also saves the README screenshots to docs/screenshots/.
 */

const API = "http://127.0.0.1:8000";
const SCREENSHOTS = process.env.SCREENSHOTS === "1";
const SHOTS = path.join(__dirname, "..", "..", "docs", "screenshots");
// The test's own operator, never a person's account. Its password is new on every
// run (create-operator --replace-password), so it is never stored anywhere.
const OPERATOR = "e2e-operator@northwind.test";
const OPERATOR_PASSWORD = randomBytes(18).toString("base64url");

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
  execFileSync("uv", ["run", "northwind-api", "create-operator", "--replace-password"], {
    cwd: path.join(__dirname, "..", ".."),
    env: { ...process.env, OPERATOR_EMAIL: OPERATOR, OPERATOR_PASSWORD },
    stdio: ["ignore", "ignore", "inherit"],
  });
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
  await expect(log.getByText(/between 7 and 11 p\.m\./)).toBeVisible();
  const sources = log.getByText(/sources? from the help center/);
  await expect(sources).toBeVisible();
  await sources.click();
  await expect(log.getByText("Disconnects at the same time every evening").first()).toBeVisible();
  await expect(input).toBeEnabled();
  await shot(page, "chat-with-sources");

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

test("a credit is confirmed, approved in the console and applied in the chat", async ({
  page,
  browser,
}) => {
  await page.goto("/");
  await page.getByLabel("A question about my bill").check();
  await page.getByRole("button", { name: "Start a chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);

  // The agent proposes; nothing happens before the customer confirms.
  const input = page.getByLabel("Your message");
  await input.fill("Can I get a credit for all this trouble?");
  await input.press("Enter");
  const log = page.getByRole("log", { name: "Conversation" });
  const card = log.getByRole("region", { name: "Requested action" });
  await expect(card).toContainText("A $25.00 service credit on your invoice for", {
    timeout: 20_000,
  });
  await expect(card).toContainText("Waiting for your answer");
  // The banner stays in view however far the conversation scrolls.
  await page.mouse.wheel(0, 2000);
  await expect(page.getByRole("note")).toBeInViewport();
  await shot(page, "confirmation");

  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card).toContainText("Waiting for a colleague's review");
  await expect(log.getByText("usually reviews these within a few hours")).toBeVisible();
  await shot(page, "colleague-review");

  // An operator, in a browser session of their own.
  const console = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const operator = await console.newPage();
  await operator.goto("/console/login");
  await operator.getByLabel("Email").fill(OPERATOR);
  await operator.getByLabel("Password").fill(OPERATOR_PASSWORD);
  await operator.getByRole("button", { name: "Sign in" }).click();
  await expect(operator).toHaveURL(/\/console$/);
  const queue = operator.getByRole("list", { name: "Approval queue" });
  // The operator's wording: the customer's name, not "your invoice".
  const item = queue.getByRole("link").filter({ hasText: "$25.00 service credit for" }).first();
  await expect(item).toContainText("Credit above $10.00");
  await shot(operator, "console-queue");
  await item.click();

  await expect(operator.getByRole("heading", { level: 1 })).toContainText(
    "$25.00 service credit for",
  );
  await expect(operator.getByRole("list", { name: "Evidence" })).toBeVisible();
  await expect(operator.getByText('"amount_cents": 2500').first()).toBeVisible();
  await expect(operator.getByRole("list", { name: "Agent trace" })).toContainText("issue_credit");
  await expect(operator.getByRole("list", { name: "Audit log" })).toContainText(
    "Confirmed by the customer",
  );
  await operator
    .getByLabel("Note for the customer (optional)")
    .fill("Repeated trouble confirmed on the account.");
  await shot(operator, "console-request");
  await operator.getByRole("button", { name: "Approve" }).click();
  await expect(operator.getByRole("status")).toContainText("Approved");
  await expect(operator.getByRole("list", { name: "Audit log" })).toContainText(
    `Approved by ${OPERATOR}`,
  );
  await console.close();

  // The customer sees it applied without reloading: the thread's event stream.
  await expect(card).toContainText("Done", { timeout: 20_000 });
  await expect(log.getByText(/^All set: a \$25\.00 service credit/)).toBeVisible();
  await shot(page, "credit-applied");
});
