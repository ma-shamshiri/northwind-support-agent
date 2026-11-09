import { describe, expect, it } from "vitest";

import { readEvents, SseParser, type SseMessage } from "./sse";

const STREAM =
  ": ping\n\n" +
  'id: 1-0\nevent: turn.started\ndata: {"turn_id":"t"}\n\n' +
  'id: 1-1\nevent: reply.delta\ndata: {"text":"Café — 😀"}\n\n' +
  "id: 1-2\nevent: turn.completed\ndata: line one\ndata: line two\n\n";

const EXPECTED: SseMessage[] = [
  { id: "1-0", event: "turn.started", data: '{"turn_id":"t"}' },
  { id: "1-1", event: "reply.delta", data: '{"text":"Café — 😀"}' },
  { id: "1-2", event: "turn.completed", data: "line one\nline two" },
];

function parseAll(chunks: string[]): SseMessage[] {
  const parser = new SseParser();
  return chunks.flatMap((chunk) => parser.feed(chunk));
}

function stream(chunks: Uint8Array[]): ReadableStream<Uint8Array> {
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) {
        controller.enqueue(chunk);
      }
      controller.close();
    },
  });
}

describe("SseParser", () => {
  it("parses a whole stream, skipping comments", () => {
    expect(parseAll([STREAM])).toEqual(EXPECTED);
  });

  it("gives the same events at every split point", () => {
    for (let i = 0; i <= STREAM.length; i++) {
      expect(parseAll([STREAM.slice(0, i), STREAM.slice(i)])).toEqual(EXPECTED);
    }
  });

  it("accepts CRLF and CR line endings, also with CRLF split between chunks", () => {
    const crlf = STREAM.replaceAll("\n", "\r\n");
    for (let i = 0; i <= crlf.length; i++) {
      expect(parseAll([crlf.slice(0, i), crlf.slice(i)])).toEqual(EXPECTED);
    }
    expect(parseAll([STREAM.replaceAll("\n", "\r")])).toEqual(EXPECTED);
  });

  it("follows the field rules of the specification", () => {
    const events = parseAll([
      "data\n\n", // a field without a colon has an empty value
      "event: custom\n\n", // no data: nothing is dispatched, the type resets
      "data:no-space\n\n",
      "id: has\0null\ndata: x\n\n", // an ID with NULL is ignored
      "retry: 1000\nunknown: y\ndata: z\n\n",
    ]);
    expect(events).toEqual([
      { id: null, event: "message", data: "" },
      { id: null, event: "message", data: "no-space" },
      { id: null, event: "message", data: "x" },
      { id: null, event: "message", data: "z" },
    ]);
  });

  it("remembers the last ID for resuming", () => {
    const parser = new SseParser();
    parser.feed("id: 7-3\ndata: a\n\ndata: b\n\n");
    expect(parser.lastEventId).toBe("7-3");
  });

  it("keeps an unfinished event until its blank line arrives", () => {
    const parser = new SseParser();
    expect(parser.feed("id: 1-0\nevent: reply.delta\ndata: x")).toEqual([]);
    expect(parser.feed("\n")).toEqual([]);
    expect(parser.feed("\n")).toEqual([{ id: "1-0", event: "reply.delta", data: "x" }]);
  });
});

describe("readEvents", () => {
  it("decodes UTF-8 characters split between network chunks", async () => {
    const bytes = new TextEncoder().encode(STREAM);
    for (const size of [1, 2, 3, 7]) {
      const chunks: Uint8Array[] = [];
      for (let i = 0; i < bytes.length; i += size) {
        chunks.push(bytes.slice(i, i + size));
      }
      const events: SseMessage[] = [];
      for await (const event of readEvents(stream(chunks))) {
        events.push(event);
      }
      expect(events).toEqual(EXPECTED);
    }
  });
});
