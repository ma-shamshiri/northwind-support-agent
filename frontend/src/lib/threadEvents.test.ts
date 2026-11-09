import { describe, expect, it, vi } from "vitest";

import { ApiError } from "./api";
import { watchThread } from "./threadEvents";

function sse(id: string, type: string): string {
  return `id: ${id}\nevent: ${type}\ndata: {"thread_id":"th"}\n\n`;
}

function stream(chunks: string[]): Response {
  const encoder = new TextEncoder();
  const body = new ReadableStream<Uint8Array>({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(encoder.encode(chunk));
      }
      controller.close();
    },
  });
  return new Response(body, { headers: { "Content-Type": "text/event-stream" } });
}

describe("watchThread", () => {
  it("reports announcements, reconnects from the last event and catches up once", async () => {
    const controller = new AbortController();
    const seen: string[] = [];
    const lastIds: (string | null)[] = [];
    const responses = [
      stream([": ping\n\n", sse("5-0", "turn.started"), sse("5-1", "turn.completed")]),
      stream([sse("6-0", "messages.changed")]),
    ];
    const open = vi.fn(async (_t: string, _th: string, lastEventId: string | null) => {
      lastIds.push(lastEventId);
      const next = responses.shift();
      if (!next) {
        controller.abort();
        throw new DOMException("aborted", "AbortError");
      }
      return next;
    });
    await watchThread("token", "th", (type) => seen.push(type), {
      signal: controller.signal,
      open,
      sleep: async () => undefined,
    });
    expect(seen).toEqual(["turn.started", "turn.completed", "reconnected", "messages.changed"]);
    expect(lastIds).toEqual([null, "5-1", "6-0"]);
  });

  it("stops for an expired session", async () => {
    const open = vi.fn(async () =>
      Response.json({ error: { code: "unauthorized", message: "x" } }, { status: 401 }),
    );
    await expect(
      watchThread("token", "th", () => undefined, {
        signal: new AbortController().signal,
        open,
        sleep: async () => undefined,
      }),
    ).rejects.toBeInstanceOf(ApiError);
  });
});
