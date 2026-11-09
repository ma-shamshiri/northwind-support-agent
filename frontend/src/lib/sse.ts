/**
 * Server-Sent Events over `fetch`.
 *
 * The browser's EventSource cannot send an Authorization header, and the API
 * authenticates with a bearer token (ADR 0001), so the stream is read from a fetch
 * response body instead. This parser follows the WHATWG event-stream format: lines end
 * in LF, CR or CRLF (also when a CRLF is split between two network chunks), lines
 * starting with ":" are comments (the API's keep-alive pings), `data` lines are joined
 * with newlines, and the last `id` seen is remembered for resuming with Last-Event-ID.
 */

export interface SseMessage {
  /** The last event ID set by the stream so far (persists across events), or null. */
  id: string | null;
  event: string;
  data: string;
}

export class SseParser {
  private buffer = "";
  // A chunk ended in CR: if the next one starts with LF, that LF ends nothing new.
  private pendingCr = false;
  private data: string[] = [];
  private event = "";
  private lastId: string | null = null;

  /** Feeds decoded text; returns the events completed by it. */
  feed(text: string): SseMessage[] {
    let input = text;
    if (this.pendingCr && input.startsWith("\n")) {
      input = input.slice(1);
    }
    this.pendingCr = false;
    this.buffer += input;

    const messages: SseMessage[] = [];
    let start = 0;
    for (let i = 0; i < this.buffer.length; i++) {
      const char = this.buffer[i];
      if (char !== "\n" && char !== "\r") {
        continue;
      }
      const line = this.buffer.slice(start, i);
      if (char === "\r") {
        if (i + 1 === this.buffer.length) {
          this.pendingCr = true;
        } else if (this.buffer[i + 1] === "\n") {
          i++;
        }
      }
      start = i + 1;
      const message = this.line(line);
      if (message) {
        messages.push(message);
      }
    }
    this.buffer = this.buffer.slice(start);
    return messages;
  }

  get lastEventId(): string | null {
    return this.lastId;
  }

  private line(line: string): SseMessage | null {
    if (line === "") {
      return this.dispatch();
    }
    if (line.startsWith(":")) {
      return null;
    }
    const colon = line.indexOf(":");
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? "" : line.slice(colon + 1);
    if (value.startsWith(" ")) {
      value = value.slice(1);
    }
    switch (field) {
      case "data":
        this.data.push(value);
        break;
      case "event":
        this.event = value;
        break;
      case "id":
        // An ID containing NULL is ignored, as the specification requires.
        if (!value.includes("\0")) {
          this.lastId = value;
        }
        break;
      default:
        // "retry" and unknown fields: the client manages its own reconnects.
        break;
    }
    return null;
  }

  private dispatch(): SseMessage | null {
    const event = this.event || "message";
    const data = this.data;
    this.data = [];
    this.event = "";
    if (data.length === 0) {
      return null;
    }
    return { id: this.lastId, event, data: data.join("\n") };
  }
}

/** The events of a response body, in order, as they arrive. */
export async function* readEvents(
  body: ReadableStream<Uint8Array>,
): AsyncGenerator<SseMessage, void, undefined> {
  const reader = body.getReader();
  // stream: true keeps a multi-byte character split between chunks intact.
  const decoder = new TextDecoder();
  const parser = new SseParser();
  try {
    for (;;) {
      const { done, value } = await reader.read();
      if (done) {
        break;
      }
      yield* parser.feed(decoder.decode(value, { stream: true }));
    }
    yield* parser.feed(decoder.decode());
  } finally {
    reader.releaseLock();
  }
}
