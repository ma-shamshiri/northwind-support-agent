import { describe, expect, it, vi } from "vitest";

import { ApiError, type TurnEvent } from "./api";
import { backoffMs, runTurn, StreamLostError } from "./turnStream";

const REQUEST = { threadId: "th", clientMessageId: "cid-1", content: "Hello" };

function sse(id: string, type: string, data: object): string {
  return `id: ${id}\nevent: ${type}\ndata: ${JSON.stringify({ turn_id: "tu", attempt: 1, ...data })}\n\n`;
}

const EVENTS = [
  sse("1-0", "turn.started", { thread_id: "th", user_message_id: "m" }),
  sse("1-1", "tool.activity", { label: "Checking your connection history" }),
  sse("1-2", "reply.delta", { text: "Your connection " }),
  sse("1-3", "reply.delta", { text: "drops every evening." }),
  sse("1-4", "turn.completed", { status: "completed", replies: [] }),
];

/** A response whose body sends these chunks, then ends or fails. One chunk per read:
 * erroring a stream discards chunks still queued, unlike a network that has already
 * delivered them. */
function streamResponse(chunks: string[], fail = false): Response {
  const encoder = new TextEncoder();
  const remaining = [...chunks];
  const body = new ReadableStream<Uint8Array>({
    pull(controller) {
      const next = remaining.shift();
      if (next !== undefined) {
        controller.enqueue(encoder.encode(next));
      } else if (fail) {
        controller.error(new TypeError("network error"));
      } else {
        controller.close();
      }
    },
  });
  return new Response(body, { status: 200, headers: { "Content-Type": "text/event-stream" } });
}

function errorResponse(status: number, code: string, retryAfter?: string): Response {
  return new Response(JSON.stringify({ error: { code, message: code, details: null } }), {
    status,
    headers: { "Content-Type": "application/json", ...(retryAfter ? { "Retry-After": retryAfter } : {}) },
  });
}

type Open = Parameters<typeof runTurn>[3]["open"];

function harness(responses: (Response | Error)[]) {
  const calls: { request: unknown; lastEventId: string | null }[] = [];
  const open: Open = vi.fn(async (_token, request, lastEventId) => {
    calls.push({ request, lastEventId });
    const next = responses.shift();
    if (next === undefined) {
      throw new Error("no more responses");
    }
    if (next instanceof Error) {
      throw next;
    }
    return next;
  });
  const events: TurnEvent[] = [];
  const states: string[] = [];
  const sleeps: number[] = [];
  const run = (maxRetries = 10) =>
    runTurn(
      "token",
      REQUEST,
      { onEvent: (e) => events.push(e), onConnection: (s) => states.push(s) },
      {
        signal: new AbortController().signal,
        open,
        maxRetries,
        sleep: async (ms) => {
          sleeps.push(ms);
        },
      },
    );
  return { run, calls, events, states, sleeps };
}

function text(events: TurnEvent[]): string {
  return events.map((e) => (e.type === "reply.delta" ? e.text : "")).join("");
}

describe("runTurn", () => {
  it("follows a turn to its end", async () => {
    const h = harness([streamResponse(EVENTS)]);
    const last = await h.run();
    expect(last.type).toBe("turn.completed");
    expect(h.events.map((e) => e.type)).toEqual([
      "turn.started",
      "tool.activity",
      "reply.delta",
      "reply.delta",
      "turn.completed",
    ]);
    expect(h.calls).toHaveLength(1);
    expect(h.calls[0]?.request).toEqual({ kind: "send", ...REQUEST });
  });

  it("resumes after a dropped connection with Last-Event-ID, without duplicates", async () => {
    const h = harness([
      streamResponse(EVENTS.slice(0, 3), true),
      // The server sends only what came after 1-2.
      streamResponse(EVENTS.slice(3)),
    ]);
    await h.run();
    expect(h.calls[1]).toEqual({
      request: { kind: "follow", threadId: "th", turnId: "tu" },
      lastEventId: "1-2",
    });
    expect(text(h.events)).toBe("Your connection drops every evening.");
    expect(h.states).toEqual(["streaming", "reconnecting", "streaming"]);
  });

  it("reconnects when the stream ends before the turn does", async () => {
    const h = harness([streamResponse(EVENTS.slice(0, 2)), streamResponse(EVENTS.slice(2))]);
    await h.run();
    expect(h.calls[1]?.lastEventId).toBe("1-1");
    expect(text(h.events)).toBe("Your connection drops every evening.");
  });

  it("resends the same message when the first request never reached the server", async () => {
    const h = harness([new TypeError("Failed to fetch"), streamResponse(EVENTS)]);
    await h.run();
    expect(h.calls.map((c) => c.request)).toEqual([
      { kind: "send", ...REQUEST },
      { kind: "send", ...REQUEST },
    ]);
  });

  it("waits as long as a restarting server asks", async () => {
    const h = harness([errorResponse(503, "shutting_down", "2"), streamResponse(EVENTS)]);
    await h.run();
    expect(h.sleeps).toEqual([2000]);
  });

  it("stops at once on an error a retry cannot fix", async () => {
    const h = harness([errorResponse(401, "unauthorized")]);
    await expect(h.run()).rejects.toMatchObject({ status: 401, code: "unauthorized" });
    expect(h.calls).toHaveLength(1);
    await expect(harness([errorResponse(409, "turn_in_progress")]).run()).rejects.toBeInstanceOf(
      ApiError,
    );
  });

  it("gives up after the retry limit, with backoff", async () => {
    const h = harness([new TypeError("x"), new TypeError("x"), new TypeError("x")]);
    await expect(h.run(2)).rejects.toBeInstanceOf(StreamLostError);
    expect(h.sleeps).toEqual([backoffMs(0), backoffMs(1)]);
    expect([backoffMs(0), backoffMs(1), backoffMs(10)]).toEqual([500, 1000, 8000]);
  });
});
