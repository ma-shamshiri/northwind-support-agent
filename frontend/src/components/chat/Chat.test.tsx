import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { loadPending, saveSession, savePending } from "@/lib/session";

import { Chat } from "./Chat";

vi.mock("next/navigation", () => ({
  useRouter: () => ({ push: vi.fn(), replace: vi.fn() }),
}));

const THREAD = "th-1";
const PENDING = { threadId: THREAD, clientMessageId: "cid-original", content: "Still there?" };

function sse(id: string, type: string, data: object): string {
  return `id: ${id}\nevent: ${type}\ndata: ${JSON.stringify({ turn_id: "tu", attempt: 1, ...data })}\n\n`;
}

const reply = {
  id: "m-2",
  thread_id: THREAD,
  role: "assistant",
  content: "Yes, I'm here.",
  client_message_id: null,
  created_at: "2026-11-09T10:00:01Z",
  kind: "answer",
  citations: null,
};

beforeEach(() => {
  // jsdom has no layout, so no scrolling.
  Element.prototype.scrollIntoView = vi.fn();
  sessionStorage.clear();
  saveSession({
    token: "token",
    threadId: THREAD,
    expiresAt: new Date(Date.now() + 3_600_000).toISOString(),
  });
});

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("Chat after a reload mid-turn", () => {
  it("sends the unanswered message again with its original ID and shows the reply once", async () => {
    savePending(PENDING);
    const requests: { url: string; init: RequestInit | undefined }[] = [];
    vi.stubGlobal(
      "fetch",
      vi.fn(async (url: string, init?: RequestInit) => {
        requests.push({ url, init });
        if (url.endsWith("/v1/config")) {
          return Response.json({ scripted_demo: false });
        }
        if (url.endsWith("/action-requests")) {
          return Response.json({ items: [] });
        }
        if (url.endsWith(`/threads/${THREAD}/events`)) {
          // The thread's announcements: none in this test.
          return Response.json({ error: { code: "not_found", message: "x" } }, { status: 404 });
        }
        if (url.includes("/messages?")) {
          // The server had stored the message before the reload.
          return Response.json({
            items: [
              {
                ...reply,
                id: "m-1",
                role: "user",
                content: PENDING.content,
                client_message_id: PENDING.clientMessageId,
                kind: null,
              },
            ],
          });
        }
        return new Response(
          sse("1-0", "turn.started", { thread_id: THREAD, user_message_id: "m-1" }) +
            sse("1-1", "reply.delta", { text: "Yes, I'm here." }) +
            sse("1-2", "turn.completed", { status: "completed", replies: [reply] }),
          { headers: { "Content-Type": "text/event-stream" } },
        );
      }),
    );

    render(<Chat />);

    await waitFor(() => expect(screen.getByText("Yes, I'm here.")).toBeTruthy());
    const post = requests.find((r) => r.init?.method === "POST");
    expect(JSON.parse(String(post?.init?.body))).toEqual({
      client_message_id: "cid-original",
      content: "Still there?",
    });
    // Shown once: the stored copy, not also the local one.
    expect(screen.getAllByText("Still there?")).toHaveLength(1);
    // Answered: nothing left to resend on the next reload.
    expect(loadPending(THREAD)).toBeNull();
    // The token went in the header, not in the URL.
    expect(requests.every((r) => !r.url.includes("token"))).toBe(true);
  });
});
