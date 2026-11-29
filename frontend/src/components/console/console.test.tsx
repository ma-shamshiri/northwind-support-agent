import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { loadOperator, type OperatorRequestDetail, saveOperator } from "@/lib/operator";

import { LoginForm } from "./LoginForm";
import { Queue } from "./Queue";
import { RequestDetail } from "./RequestDetail";

const replace = vi.fn();
// One object, like Next's router: a new one per render would restart every effect that
// depends on it.
const router = { push: vi.fn(), replace };
vi.mock("next/navigation", () => ({
  useRouter: () => router,
}));

const queued = {
  id: "ar-1",
  thread_id: "th-1",
  action: "issue_credit",
  summary: "A $25.00 service credit for your October 1 to October 31, 2026 billing period, shown on your next invoice",
  operator_summary:
    "$25.00 service credit for Dana Reyes for the October 1 to October 31, 2026 billing period, shown on the next invoice",
  customer_name: "Dana Reyes",
  status: "pending_approval" as const,
  credit_cents: 2500,
  rule: "credit_above_threshold",
  created_at: "2026-11-09T16:00:00Z",
  updated_at: "2026-11-09T16:01:00Z",
  expires_at: "2026-11-10T16:01:00Z",
  age_seconds: 300,
  expires_in_seconds: 86_100,
};

const detail: OperatorRequestDetail = {
  ...queued,
  arguments: {
    invoice_id: "inv-1",
    amount_cents: 2500,
    reason_code: "service_issue",
    note: "41 disconnects in 14 days, confirmed in history",
  },
  agent_note: "41 disconnects in 14 days, confirmed in history",
  evidence: [{ tool: "get_device_status", result: '{"disconnects": 41}' }],
  policy: { needs_approval: true, rule: "credit_above_threshold" },
  decision_note: null,
  decided_by: null,
  result: null,
  messages: [
    {
      id: "m-1",
      thread_id: "th-1",
      role: "user",
      content: "I want $25 back",
      client_message_id: "c",
      created_at: "2026-11-09T16:00:00Z",
      kind: null,
      citations: null,
    },
  ],
  trace: [
    { kind: "customer", name: null, arguments: null, status: null, text: "I want $25 back" },
    {
      kind: "tool_call",
      name: "issue_credit",
      arguments: { amount_cents: 2500 },
      status: null,
      text: null,
    },
    {
      kind: "tool_result",
      name: "issue_credit",
      arguments: null,
      status: "awaiting_confirmation",
      text: '{"request_id": "ar-1"}',
    },
  ],
  audit: [
    {
      id: 1,
      event: "proposed",
      actor_type: "agent",
      actor: null,
      details: {},
      created_at: "2026-11-09T16:00:00Z",
    },
    {
      id: 2,
      event: "confirmed",
      actor_type: "customer",
      actor: null,
      details: { by: "button" },
      created_at: "2026-11-09T16:01:00Z",
    },
  ],
};

beforeEach(() => {
  sessionStorage.clear();
  replace.mockReset();
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function signedIn() {
  saveOperator({
    token: "op-token",
    email: "op@example.com",
    expiresAt: new Date(Date.now() + 3_600_000).toISOString(),
  });
}

describe("Queue", () => {
  it("lists the waiting requests with their reason, age and expiry", async () => {
    signedIn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ items: [queued] })),
    );
    render(<Queue />);
    // The operator's wording and the customer's name, not "your invoice".
    expect(await screen.findByText(queued.operator_summary)).toBeTruthy();
    expect(screen.getByText("Dana Reyes")).toBeTruthy();
    expect(screen.queryByText(queued.summary)).toBeNull();
    expect(screen.getByText("Credit above $10.00")).toBeTruthy();
    expect(screen.getByText("Waiting 5 min")).toBeTruthy();
    expect(screen.getByText("Expires in 23 h 55 min")).toBeTruthy();
    expect(screen.getByText("Service credit")).toBeTruthy();
    expect(screen.getByText("$25.00")).toBeTruthy();
    const queue = screen.getByRole("list", { name: "Approval queue" });
    expect(within(queue).getByRole("link").getAttribute("href")).toBe("/console/requests/ar-1");
  });

  it("sends someone without an operator session to the login page", async () => {
    render(<Queue />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/console/login"));
  });

  it("explains an unreachable service in words, and can try again", async () => {
    signedIn();
    const fetch = vi
      .fn()
      .mockRejectedValueOnce(new TypeError("Failed to fetch"))
      // A new response each time: a body can be read only once.
      .mockImplementation(async () => Response.json({ items: [] }));
    vi.stubGlobal("fetch", fetch);
    render(<Queue />);
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("can't be reached");
    expect(alert.textContent).not.toContain("Failed to fetch");
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Nothing is waiting for a decision.")).toBeTruthy();
    expect(fetch).toHaveBeenCalledTimes(2);
  });

  it("says an ended session is why the sign-in page is shown", async () => {
    signedIn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({ error: { code: "unauthorized", message: "No." } }, { status: 401 }),
      ),
    );
    render(<Queue />);
    await waitFor(() => expect(loadOperator()).toBeNull());
    await waitFor(() => expect(replace).toHaveBeenLastCalledWith("/console/login?ended=1"));
    cleanup();

    window.history.replaceState(null, "", "/console/login?ended=1");
    render(<LoginForm />);
    expect(screen.getByRole("status").textContent).toContain("Your operator session has ended");
    window.history.replaceState(null, "", "/");
  });

  it("sends a customer token back to the login page", async () => {
    signedIn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({ error: { code: "forbidden", message: "No." } }, { status: 403 }),
      ),
    );
    render(<Queue />);
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/console/login"));
    expect(loadOperator()).toBeNull();
  });
});

describe("RequestDetail", () => {
  it("shows the action, the reason, the trace and the audit, and approves with a note", async () => {
    signedIn();
    const calls: { url: string; init?: RequestInit | undefined }[] = [];
    let decided = false;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        calls.push({ url, init });
        if (url.endsWith("/decision")) {
          decided = true;
          return Response.json({ ...queued, status: "approved" });
        }
        return Response.json(decided ? { ...detail, status: "approved" } : detail);
      }),
    );
    render(<RequestDetail id="ar-1" />);
    expect(await screen.findByRole("heading", { name: queued.operator_summary })).toBeTruthy();
    // The model's note next to the records it should be supported by.
    expect(screen.getAllByText("41 disconnects in 14 days, confirmed in history")).toBeTruthy();
    const evidence = screen.getByRole("list", { name: "Evidence" });
    expect(evidence.textContent).toContain("Devices and connection history");
    expect(evidence.textContent).toContain('{"disconnects": 41}');
    // Also as fields an operator can read at a glance; the record itself is unchanged.
    const record = within(evidence).getByRole("group", { name: "Devices and connection history" });
    expect(record.querySelector("dt")?.textContent).toBe("Disconnects");
    expect(record.querySelector("dd")?.textContent).toBe("41");
    expect(screen.getByText("Credit above $10.00")).toBeTruthy();
    expect(screen.getByText(/"reason_code": "service_issue"/)).toBeTruthy();
    expect(screen.getByText(/Tool call:/).textContent).toContain("issue_credit");
    expect(screen.getByText(/awaiting_confirmation/)).toBeTruthy();
    expect(screen.getByText("Confirmed by the customer (customer)")).toBeTruthy();

    fireEvent.change(screen.getByLabelText("Note for the customer (optional)"), {
      target: { value: "Drops confirmed in the history." },
    });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByRole("status")).toBeTruthy();
    const post = calls.find((c) => c.url.endsWith("/decision"));
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      decision: "approve",
      note: "Drops confirmed in the history.",
    });
    // Decided: no more buttons.
    await waitFor(() => expect(screen.queryByRole("button", { name: "Approve" })).toBeNull());
  });

  it("offers no decision for a request that is not waiting", async () => {
    signedIn();
    vi.stubGlobal(
      "fetch",
      vi.fn(async () => Response.json({ ...detail, status: "executed" })),
    );
    render(<RequestDetail id="ar-1" />);
    expect(await screen.findByText("Dana Reyes · Done")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
});

describe("LoginForm", () => {
  it("shows the API's message for wrong credentials", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json(
          { error: { code: "invalid_credentials", message: "Email or password is incorrect." } },
          { status: 401 },
        ),
      ),
    );
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "op@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "wrong" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe(
      "Email or password is incorrect.",
    );
    expect(loadOperator()).toBeNull();
  });

  it("keeps the session in sessionStorage and opens the queue", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(async () =>
        Response.json({
          token: "op-token",
          expires_at: new Date(Date.now() + 3_600_000).toISOString(),
          user: { email: "op@example.com" },
        }),
      ),
    );
    render(<LoginForm />);
    fireEvent.change(screen.getByLabelText("Email"), { target: { value: "op@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "right" } });
    fireEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(replace).toHaveBeenCalledWith("/console"));
    expect(loadOperator()?.email).toBe("op@example.com");
    expect(localStorage.length).toBe(0);
  });
});
