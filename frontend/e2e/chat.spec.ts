import { randomBytes } from "node:crypto";
import path from "node:path";

import { expect, type Locator, test, type Page } from "@playwright/test";

import { checkScreen } from "./checks";
import { API, createOperator } from "./target";

/**
 * The main paths, on a desktop and on a phone: start a session, send a message and see
 * the reply stream in with tool activity and a citation; ask for a credit above the
 * agent's limit, confirm it, have an operator approve it in the console and see it
 * applied; book a visit; reload in the middle of a reply; the same two flows by
 * keyboard only. Every main screen is checked for accessibility on the way.
 * With SCREENSHOTS=1 the desktop run also saves the README screenshots to
 * docs/screenshots/. The two tests tagged @cluster also run against the local cluster.
 */

const SCREENSHOTS = process.env.SCREENSHOTS === "1";
const SHOTS = path.join(__dirname, "..", "..", "docs", "screenshots");
// The test's own operator, never a person's account. Its password is new on every
// run (create-operator --replace-password), so it is never stored anywhere.
const OPERATOR = "e2e-operator@northwind.test";
const OPERATOR_PASSWORD = randomBytes(18).toString("base64url");

async function shot(page: Page, name: string) {
  if (SCREENSHOTS && test.info().project.name === "desktop") {
    await page.screenshot({ path: path.join(SHOTS, `${name}.png`), fullPage: false });
  }
}

test.beforeAll(async ({ request }) => {
  // A real model here would cost money on every run: refuse to start without the
  // scripted demo mode.
  const config = await (await request.get(`${API}/v1/config`)).json();
  expect(config, "the API must run with AGENT_SCRIPTED_DEMO=true").toEqual({ scripted_demo: true });
  createOperator(OPERATOR, OPERATOR_PASSWORD);
});

/** A new browser for the operator, the same kind of device as the customer's. */
async function operatorPage(browser: import("@playwright/test").Browser) {
  const { viewport, isMobile, hasTouch } = test.info().project.use;
  const context = await browser.newContext({
    viewport: viewport ?? null,
    isMobile: isMobile ?? false,
    hasTouch: hasTouch ?? false,
  });
  return { context, page: await context.newPage() };
}

async function startChat(page: Page, scenario: string) {
  await page.goto("/");
  await page.getByLabel(scenario).check();
  await page.getByRole("button", { name: "Start a demo chat" }).click();
  await expect(page).toHaveURL(/\/chat$/);
}

async function say(page: Page, text: string) {
  const input = page.getByLabel("Your message");
  await input.fill(text);
  await input.press("Enter");
}

/** Waits until no reply is being written. */
async function answered(page: Page) {
  await expect(page.locator("[aria-busy=true]")).toHaveCount(0, { timeout: 30_000 });
}

test("a customer gets a streamed reply with tool activity and a citation", { tag: "@cluster" }, async ({
  page,
}) => {
  await page.goto("/");
  await expect(page.getByRole("note")).toContainText("Scripted demo mode");
  await expect(page.getByText("Everything here is fictional")).toBeVisible();
  // The way to start is in view without scrolling, on a phone too.
  await expect(page.getByRole("button", { name: "Start a demo chat" })).toBeInViewport({ ratio: 1 });
  await checkScreen(page, "landing");
  await page.getByLabel("My internet drops every evening").check();
  await shot(page, "landing");
  await page.getByRole("button", { name: "Start a demo chat" }).click();

  await expect(page).toHaveURL(/\/chat$/);
  await checkScreen(page, "empty chat");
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
  // The excerpt reads as text: no markdown left in it.
  const source = log.locator("details details").first();
  await source.locator("summary").click();
  const excerpt = source.locator("blockquote");
  await expect(excerpt).toBeVisible();
  await expect(excerpt).not.toContainText("##");
  await checkScreen(page, "chat with sources");
  await source.locator("summary").click();
  await shot(page, "chat-with-sources");

  // The same chat at phone width.
  if (SCREENSHOTS && test.info().project.name === "desktop") {
    await page.setViewportSize({ width: 390, height: 844 });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await shot(page, "phone");
  }

  // Tokens stay in sessionStorage, never localStorage.
  const local = await page.evaluate(() => Object.keys(localStorage).filter((k) => k.startsWith("northwind")));
  expect(local).toEqual([]);
});

test("a credit is confirmed, approved in the console and applied in the chat", { tag: "@cluster" }, async ({
  page,
  browser,
}) => {
  await startChat(page, "A question about my bill");

  // The agent proposes; nothing happens before the customer confirms.
  const input = page.getByLabel("Your message");
  await input.fill("Can I get a credit for all this trouble?");
  await input.press("Enter");
  const log = page.getByRole("log", { name: "Conversation" });
  const card = log.getByRole("group", { name: "Requested action" });
  await expect(card).toContainText("A $25.00 service credit for your", {
    timeout: 20_000,
  });
  await expect(card).toContainText("Waiting for your answer");
  // The banner stays in view however far the conversation scrolls.
  await page.mouse.wheel(0, 2000);
  await expect(page.getByRole("note")).toBeInViewport();
  await checkScreen(page, "proposal");
  await shot(page, "confirmation");

  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card).toContainText("Waiting for a colleague's review");
  await expect(log.getByText("usually reviews these within a few hours")).toBeVisible();
  await shot(page, "colleague-review");

  // An operator, in a browser session of their own.
  const { context: console, page: operator } = await operatorPage(browser);
  await operator.goto("/console/login");
  await checkScreen(operator, "operator sign-in");
  await operator.getByLabel("Email").fill(OPERATOR);
  await operator.getByLabel("Password").fill(OPERATOR_PASSWORD);
  await operator.getByRole("button", { name: "Sign in" }).click();
  await expect(operator).toHaveURL(/\/console$/);
  const queue = operator.getByRole("list", { name: "Approval queue" });
  // The operator's wording: the customer's name, not "your invoice".
  const item = queue.getByRole("link").filter({ hasText: "$25.00 service credit for" }).first();
  await expect(item).toContainText("Credit above $10.00");
  await expect(item).toContainText("$25.00");
  await checkScreen(operator, "queue");
  await shot(operator, "console-queue");
  await item.click();

  await expect(operator.getByRole("heading", { level: 1 })).toContainText(
    "$25.00 service credit for",
  );
  await expect(operator.getByRole("list", { name: "Evidence" })).toBeVisible();
  await expect(operator.getByText('"amount_cents": 2500').first()).toBeVisible();
  await operator.getByRole("heading", { name: "What the agent did" }).click();
  await expect(operator.getByRole("list", { name: "Agent trace" })).toContainText("issue_credit");
  await expect(operator.getByRole("list", { name: "Audit log" })).toContainText(
    "Confirmed by the customer",
  );
  await operator
    .getByLabel("Note for the customer (optional)")
    .fill("Repeated trouble confirmed on the account.");
  await checkScreen(operator, "request detail");
  // The screenshot shows the top: the summary, the evidence and the decision.
  await operator.evaluate(() => window.scrollTo(0, 0));
  await shot(operator, "console-request");
  await operator.getByRole("button", { name: "Approve" }).click();
  await expect(operator.getByRole("status")).toContainText("Approved");
  await expect(operator.getByRole("list", { name: "Audit log" })).toContainText(
    `Approved by ${OPERATOR}`,
  );
  await checkScreen(operator, "decided request");
  await operator.getByRole("button", { name: "Sign out" }).click();
  await expect(operator).toHaveURL(/\/console\/login$/);
  // Signed out means out: the queue sends the browser back.
  await operator.goto("/console");
  await expect(operator).toHaveURL(/\/console\/login$/);
  await console.close();

  // The customer sees it applied without reloading: the thread's event stream.
  await expect(card).toContainText("Done", { timeout: 20_000 });
  await expect(log.getByText(/^All set: a \$25\.00 service credit/)).toBeVisible();
  // The earlier reply no longer says the request is waiting.
  await expect(log.getByText("Was sent for a colleague's review")).toBeVisible();
  await checkScreen(page, "credit applied");
  await shot(page, "credit-applied");
});

test("a technician visit is booked with readable times", async ({ page }) => {
  await startChat(page, "My internet drops every evening");
  await say(page, "Can you book a technician visit?");
  await answered(page);
  const log = page.getByRole("log", { name: "Conversation" });
  // "Monday, November 30, 8 a.m. to noon", never a timestamp.
  await expect(log.getByText(/1\. \w+day, \w+ \d{1,2}, \d{1,2}(:\d\d)? [ap]\.m\./)).toBeVisible();
  await say(page, "The first one, please");
  const card = log.getByRole("group", { name: "Requested action" });
  await expect(card).toContainText("Technician visit", { timeout: 20_000 });
  await expect(card).toContainText(/A technician visit on \w+day, \w+ \d{1,2},/);
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card).toContainText("Done", { timeout: 20_000 });
  await expect(log).not.toContainText(/\d{4}-\d\d-\d\dT/);
  await checkScreen(page, "booked visit");
});

test("a reload in the middle of a reply shows it once", async ({ page }) => {
  await startChat(page, "My internet drops every evening");
  await say(page, "My internet drops every evening, what's going on?");
  await expect(page.locator("[aria-busy=true]").getByText("I checked your gateway")).toBeVisible();
  await page.reload();
  const log = page.getByRole("log", { name: "Conversation" });
  await expect(log.getByText(/between 7 and 11 p\.m\./)).toBeVisible({ timeout: 30_000 });
  await answered(page);
  await expect(log.getByText("My internet drops every evening, what's going on?")).toHaveCount(1);
  await expect(log.getByText(/between 7 and 11 p\.m\./)).toHaveCount(1);
});

test("ended sessions, a missing page and a refused microphone say what to do", async ({ page }) => {
  await startChat(page, "My internet drops every evening");
  await page.evaluate(() => {
    navigator.mediaDevices.getUserMedia = () =>
      Promise.reject(new DOMException("refused", "NotAllowedError"));
  });
  await page.getByRole("button", { name: "Talk to us" }).click();
  await expect(page.getByRole("region", { name: "Voice call" }).getByRole("alert")).toContainText(
    "Allow it in your browser's site settings",
  );
  await checkScreen(page, "microphone refused");

  // A token the API no longer accepts.
  await page.evaluate(() => {
    const session = JSON.parse(sessionStorage.getItem("northwind.session") ?? "{}");
    sessionStorage.setItem("northwind.session", JSON.stringify({ ...session, token: "ended" }));
  });
  await page.reload();
  await expect(page.getByText("Your demo session has ended")).toBeVisible();
  await expect(page.getByRole("note")).toContainText("Scripted demo mode");
  await checkScreen(page, "session ended");

  await page.goto("/no-such-page");
  await expect(page.getByRole("heading", { level: 1, name: "Page not found" })).toBeVisible();
  await expect(page.getByRole("link", { name: "Go to the start page" })).toBeVisible();
  await checkScreen(page, "not found");
});

/** Presses Tab until the element has focus; fails if it cannot be reached. */
async function tabTo(page: Page, target: Locator, key = "Tab") {
  await expect(target).toBeVisible({ timeout: 30_000 });
  for (let i = 0; i < 60; i++) {
    if (await target.evaluate((el) => el === document.activeElement)) {
      return;
    }
    await page.keyboard.press(key);
  }
  throw new Error(`not reachable with ${key}: ${target}`);
}

test("the main flows work with a keyboard alone", async ({ page, browser }) => {
  test.skip(test.info().project.name !== "desktop", "a phone has no Tab key");
  await page.goto("/");
  await tabTo(page, page.getByRole("radio", { name: /Surprise me/ }));
  // Arrow keys choose within the group; Enter starts.
  for (let i = 0; i < 3; i++) {
    await page.keyboard.press("ArrowDown");
  }
  await expect(page.getByLabel("A question about my bill")).toBeChecked();
  await page.keyboard.press("Enter");
  await expect(page).toHaveURL(/\/chat$/);

  await expect(page.getByLabel("Your message")).toBeFocused();
  await page.keyboard.type("Can I get a credit for all this trouble?");
  await page.keyboard.press("Enter");
  const card = page.getByRole("group", { name: "Requested action" });
  const confirm = card.getByRole("button", { name: "Confirm" });
  await expect(confirm).toBeEnabled({ timeout: 30_000 });
  await tabTo(page, confirm, "Shift+Tab");
  await page.keyboard.press("Enter");
  await expect(card).toContainText("Waiting for a colleague's review");
  // Focus stays with the request, not lost to the page.
  await expect(card).toBeFocused();

  const { context, page: operator } = await operatorPage(browser);
  await operator.goto("/console/login");
  await tabTo(operator, operator.getByLabel("Email"));
  await operator.keyboard.type(OPERATOR);
  await operator.keyboard.press("Tab");
  await operator.keyboard.type(OPERATOR_PASSWORD);
  await operator.keyboard.press("Enter");
  const queue = operator.getByRole("list", { name: "Approval queue" });
  await tabTo(operator, queue.getByRole("link").first());
  await operator.keyboard.press("Enter");
  await tabTo(operator, operator.getByRole("button", { name: "Reject" }));
  await operator.keyboard.press("Enter");
  await expect(operator.getByRole("status")).toContainText("Rejected");
  await tabTo(operator, operator.getByRole("button", { name: "Sign out" }), "Shift+Tab");
  await operator.keyboard.press("Enter");
  await expect(operator).toHaveURL(/\/console\/login$/);
  await context.close();

  await expect(card).toContainText("Not approved", { timeout: 20_000 });
});
