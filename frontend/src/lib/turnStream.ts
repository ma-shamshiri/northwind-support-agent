/**
 * Sends a message and follows its turn's events until the turn ends, reconnecting
 * after a dropped connection.
 *
 * - The first request is the message POST itself, with Accept: text/event-stream.
 * - If the connection drops (network error, server restart, stream closed early), the
 *   client reconnects to the turn's events with Last-Event-ID and receives only what
 *   it missed. Before the turn ID is known, it sends the same message again with the
 *   same client_message_id: the API stores it once and returns the existing turn.
 * - The API itself survives a restart mid-turn: another process takes the turn over
 *   and the stream continues with `turn.restarted`.
 * - Errors that a retry cannot fix (expired session, invalid message) end it at once.
 */

import {
  ApiError,
  errorFrom,
  isTerminal,
  openTurnStream,
  toTurnEvent,
  type TurnEvent,
} from "./api";
import { readEvents } from "./sse";

export interface TurnRequest {
  threadId: string;
  clientMessageId: string;
  content: string;
}

export interface TurnCallbacks {
  onEvent: (event: TurnEvent) => void;
  onConnection: (state: "streaming" | "reconnecting") => void;
}

export interface TurnOptions {
  signal: AbortSignal;
  /** Attempts after the first before giving up (about a minute with the defaults). */
  maxRetries?: number;
  sleep?: (ms: number) => Promise<void>;
  open?: typeof openTurnStream;
}

// Server-side problems that a later attempt may not have: restarts, overload.
const RETRYABLE_STATUS = new Set([502, 503, 504]);

export function backoffMs(retry: number): number {
  return Math.min(500 * 2 ** retry, 8000);
}

const defaultSleep = (ms: number) => new Promise<void>((resolve) => setTimeout(resolve, ms));

export class StreamLostError extends Error {
  constructor() {
    super("The connection to the assistant was lost. Your message is safe; please retry.");
    this.name = "StreamLostError";
  }
}

/** Resolves with the terminal event (`turn.completed` or `error`). */
export async function runTurn(
  token: string,
  request: TurnRequest,
  callbacks: TurnCallbacks,
  options: TurnOptions,
): Promise<TurnEvent> {
  const sleep = options.sleep ?? defaultSleep;
  const open = options.open ?? openTurnStream;
  const maxRetries = options.maxRetries ?? 10;
  let turnId: string | null = null;
  let lastEventId: string | null = null;

  for (let retry = 0; ; retry++) {
    let waitMs = backoffMs(retry);
    try {
      const response = await open(
        token,
        turnId
          ? { kind: "follow", threadId: request.threadId, turnId }
          : { kind: "send", ...request },
        lastEventId,
        options.signal,
      );
      if (!response.ok || !response.body) {
        const error = await errorFrom(response);
        if (!RETRYABLE_STATUS.has(error.status)) {
          throw error;
        }
        if (error.retryAfterSeconds) {
          waitMs = Math.max(waitMs, error.retryAfterSeconds * 1000);
        }
      } else {
        callbacks.onConnection("streaming");
        for await (const message of readEvents(response.body)) {
          lastEventId = message.id ?? lastEventId;
          const event = toTurnEvent(message.event, message.data);
          if (!event) {
            continue;
          }
          turnId = event.turn_id;
          callbacks.onEvent(event);
          if (isTerminal(event)) {
            return event;
          }
        }
        // The stream ended before the turn did: reconnect.
      }
    } catch (error) {
      if (options.signal.aborted || error instanceof ApiError) {
        throw error;
      }
      // A network error: reconnect.
    }
    if (retry >= maxRetries) {
      throw new StreamLostError();
    }
    callbacks.onConnection("reconnecting");
    await sleep(waitMs);
  }
}
