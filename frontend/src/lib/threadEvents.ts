/**
 * Keeps the thread's event stream open while the conversation is on screen.
 *
 * The thread stream announces what happens without the customer asking: a confirmed
 * request running in a background turn, an operator's decision, an expiry. The chat
 * reloads its messages and requests on each announcement, so the stream carries no
 * content of its own and nothing is lost when it drops: the client reconnects with
 * Last-Event-ID and reloads once, which catches up on anything missed meanwhile.
 */

import { ApiError, errorFrom, openThreadEvents } from "./api";
import { readEvents } from "./sse";
import { backoffMs } from "./turnStream";

export type ThreadEventType = "turn.started" | "turn.completed" | "messages.changed";

const TYPES: ReadonlySet<string> = new Set<ThreadEventType>([
  "turn.started",
  "turn.completed",
  "messages.changed",
]);

export interface WatchOptions {
  signal: AbortSignal;
  sleep?: (ms: number) => Promise<void>;
  open?: typeof openThreadEvents;
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

/**
 * Calls `onChange` for every announcement, and once after each reconnect. Runs until
 * the signal aborts; rejects only for an error a retry cannot fix (an expired session).
 */
export async function watchThread(
  token: string,
  threadId: string,
  onChange: (type: ThreadEventType | "reconnected") => void,
  options: WatchOptions,
): Promise<void> {
  const sleep = options.sleep ?? defaultSleep;
  const open = options.open ?? openThreadEvents;
  let lastEventId: string | null = null;
  for (let retry = 0; !options.signal.aborted; ) {
    try {
      const response = await open(token, threadId, lastEventId, options.signal);
      if (!response.ok || !response.body) {
        const error = await errorFrom(response);
        if (error.status === 401 || error.status === 403 || error.status === 404) {
          throw error;
        }
      } else {
        if (retry > 0) {
          onChange("reconnected");
        }
        retry = 0;
        for await (const message of readEvents(response.body)) {
          lastEventId = message.id ?? lastEventId;
          if (TYPES.has(message.event)) {
            onChange(message.event as ThreadEventType);
          }
        }
      }
    } catch (error) {
      if (options.signal.aborted) {
        return;
      }
      if (error instanceof ApiError) {
        throw error;
      }
      // A network error: reconnect.
    }
    await sleep(backoffMs(retry));
    retry = Math.min(retry + 1, 6);
  }
}
