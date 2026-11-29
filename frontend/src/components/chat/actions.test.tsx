import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import type { ActionRequest } from "@/lib/api";
import { saveSession } from "@/lib/session";

import { Chat } from "./Chat";
import { ActionCard } from "./ActionCard";
import { AssistantMessage } from "./MessageView";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

function request(overrides: Partial<ActionRequest> = {}): ActionRequest {
  return {
    id: "ar-1",
    thread_id: "th-1",
    action: "issue_credit",
    summary: "A $25.00 service credit for your October 1 to October 31, 2026 billing period, shown on your next invoice",
    status: "proposed",
    expires_at: "2026-11-09T16:30:00Z",
    created_at: "2026-11-09T16:00:00Z",
    updated_at: "2026-11-09T16:00:00Z",
    decision_note: null,
    ...overrides,
  };
}

describe("ActionCard", () => {
  it("asks for an answer and sends the one the customer chose", async () => {
    const onAnswer = vi.fn(async () => undefined);
    render(<ActionCard request={request()} answerable disabled={false} onAnswer={onAnswer} />);
    expect(screen.getByText(/Waiting for your answer/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Confirm" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith("confirm"));
    fireEvent.click(screen.getByRole("button", { name: "No, thanks" }));
    await waitFor(() => expect(onAnswer).toHaveBeenCalledWith("decline"));
  });

  it("offers no buttons for an older proposal or while the assistant answers", () => {
    const { rerender } = render(
      <ActionCard request={request()} answerable={false} disabled={false} onAnswer={vi.fn()} />,
    );
    expect(screen.queryByRole("button")).toBeNull();
    rerender(<ActionCard request={request()} answerable disabled onAnswer={vi.fn()} />);
    expect(
      (screen.getByRole("button", { name: "Confirm" }) as HTMLButtonElement).disabled,
    ).toBe(true);
  });

  it.each([
    ["pending_approval", "Waiting for a colleague's review"],
    ["executed", "Done"],
    ["cancelled", "Withdrawn"],
    ["expired", "Expired"],
  ] as const)("shows a %s request as %s, without buttons", (status, label) => {
    render(
      <ActionCard request={request({ status })} answerable disabled={false} onAnswer={vi.fn()} />,
    );
    expect(screen.getByText(label)).toBeTruthy();
    expect(screen.queryByRole("button")).toBeNull();
  });

  it("passes on the colleague's note with a rejection", () => {
    render(
      <ActionCard
        request={request({ status: "rejected", decision_note: "Already credited last week." })}
        answerable={false}
        disabled={false}
        onAnswer={vi.fn()}
      />,
    );
    expect(screen.getByText("Not approved")).toBeTruthy();
    expect(screen.getByText("Note from our team: Already credited last week.")).toBeTruthy();
  });
});

describe("A reply that sent a request for review", () => {
  it.each([
    [false, "Waiting for a colleague's review"],
    [true, "Was sent for a colleague's review"],
  ])("says what is still true (decided: %s)", (reviewOver, label) => {
    render(
      <ul>
        <AssistantMessage
          content="Confirmed."
          kind="approval_pending"
          citations={[]}
          reviewOver={reviewOver}
        />
      </ul>,
    );
    expect(screen.getByText(label)).toBeTruthy();
  });
});

describe("Sources", () => {
  it("lets the customer open a source to read the cited excerpt", () => {
    const citations = [
      {
        document_id: "service-credit-policy",
        section_slug: "approval",
        title: "Service credit policy",
        section: "Approval",
        excerpt: "Credits above $10: need approval by an operator before they are issued.",
      },
    ];
    render(
      <ul>
        <AssistantMessage content="A colleague reviews it." kind="answer" citations={citations} />
      </ul>,
    );
    const excerpt = screen.getByText(/need approval by an operator/);
    const source = excerpt.closest("details");
    expect(source?.open).toBe(false);
    fireEvent.click(screen.getByText("Service credit policy"));
    expect(source?.open).toBe(true);
  });
});

describe("Chat with a proposal", () => {
  const THREAD = "th-1";
  const proposal = {
    id: "m-2",
    thread_id: THREAD,
    role: "assistant",
    content: "Shall I go ahead?",
    client_message_id: null,
    created_at: "2026-11-09T16:00:01Z",
    kind: "confirmation_request",
    citations: null,
    action_request_id: "ar-1",
  };
  let confirmed = false;

  beforeEach(() => {
    Element.prototype.scrollIntoView = vi.fn();
    sessionStorage.clear();
    confirmed = false;
    saveSession({
      token: "token",
      threadId: THREAD,
      expiresAt: new Date(Date.now() + 3_600_000).toISOString(),
    });
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        if (url.endsWith("/v1/config")) {
          return Response.json({ scripted_demo: true });
        }
        if (url.endsWith("/ar-1/confirm") && init?.method === "POST") {
          confirmed = true;
          return Response.json(request({ status: "pending_approval" }));
        }
        if (url.endsWith("/action-requests")) {
          return Response.json({
            items: [request({ status: confirmed ? "pending_approval" : "proposed" })],
          });
        }
        if (url.includes("/messages?")) {
          return Response.json({ items: [proposal] });
        }
        return Response.json({ error: { code: "not_found", message: "x" } }, { status: 404 });
      }),
    );
  });

  it("confirms with the button and shows the request waiting for a colleague", async () => {
    render(<Chat />);
    const confirm = await screen.findByRole("button", { name: "Confirm" });
    expect(screen.getByText(/A \$25\.00 service credit/)).toBeTruthy();
    fireEvent.click(confirm);
    await waitFor(() => expect(screen.getByText("Waiting for a colleague's review")).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
    // The button that had focus is gone; focus stays with the request.
    await waitFor(() =>
      expect(document.activeElement).toBe(screen.getByRole("group", { name: "Requested action" })),
    );
  });

  it("keeps the demo banner in the sticky top bar with the header", async () => {
    render(<Chat />);
    const banner = await screen.findByRole("note");
    const header = screen.getByRole("banner");
    // Inside the header, so it stays wherever the header stays.
    expect(header.contains(banner)).toBe(true);
    expect(header.parentElement?.className).toMatch(/top/);
  });
});

describe("Chat with a proposal that runs out", () => {
  afterEach(() => vi.useRealTimers());

  it("asks the server again at the deadline and drops the buttons", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    Element.prototype.scrollIntoView = vi.fn();
    sessionStorage.clear();
    saveSession({
      token: "token",
      threadId: "th-1",
      expiresAt: new Date(Date.now() + 3_600_000).toISOString(),
    });
    const deadline = Date.now() + 60_000;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string) => {
        if (url.endsWith("/v1/config")) {
          return Response.json({ scripted_demo: false });
        }
        if (url.endsWith("/action-requests")) {
          const status = Date.now() > deadline ? "expired" : "proposed";
          return Response.json({
            items: [request({ status, expires_at: new Date(deadline).toISOString() })],
          });
        }
        if (url.includes("/messages?")) {
          return Response.json({
            items: [
              {
                id: "m-2",
                thread_id: "th-1",
                role: "assistant",
                content: "Shall I go ahead?",
                client_message_id: null,
                created_at: "2026-11-09T16:00:01Z",
                kind: "confirmation_request",
                citations: null,
                action_request_id: "ar-1",
              },
            ],
          });
        }
        return Response.json({ error: { code: "not_found", message: "x" } }, { status: 404 });
      }),
    );
    render(<Chat />);
    await screen.findByRole("button", { name: "Confirm" });
    await act(() => vi.advanceTimersByTimeAsync(62_000));
    await waitFor(() => expect(screen.getByText("Expired")).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Confirm" })).toBeNull();
  });
});
