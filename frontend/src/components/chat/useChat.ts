"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { answerActionRequest, ApiError, listActionRequests, listMessages } from "@/lib/api";
import { chatReducer, initialState } from "@/lib/chatState";
import { loadPending, savePending, type PendingMessage, type StoredSession } from "@/lib/session";
import { watchThread } from "@/lib/threadEvents";
import { runTurn } from "@/lib/turnStream";

function messageFor(error: unknown): string {
  if (error instanceof ApiError) {
    if (error.code === "turn_in_progress") {
      return "The assistant is still answering another message in this chat. Please wait a moment.";
    }
    return error.message;
  }
  if (error instanceof Error && error.name === "StreamLostError") {
    return error.message;
  }
  return "Something went wrong. Your message is safe; please try again.";
}

/**
 * The chat for one session: loads the transcript, sends messages and follows their
 * turns. A message is kept in sessionStorage until its turn completes; after a reload
 * it is sent again with the same ID, which attaches to the same turn.
 *
 * It also keeps the thread's event stream open (threadEvents.ts) and reloads the
 * transcript and the action requests when something happens in the background: a
 * confirmed request ran, an operator decided, a request expired.
 */
export function useChat(session: StoredSession, onExpired: () => void) {
  const [state, dispatch] = useReducer(chatReducer, initialState);
  const running = useRef<AbortController | null>(null);
  // Ends the current wait between reconnect attempts.
  const wake = useRef<() => void>(() => undefined);
  const wait = useCallback(
    (ms: number) =>
      new Promise<void>((resolve) => {
        const timer = setTimeout(resolve, ms);
        wake.current = () => {
          clearTimeout(timer);
          resolve();
        };
      }),
    [],
  );

  const refresh = useCallback(async () => {
    try {
      const [messages, requests] = await Promise.all([
        listMessages(session.token, session.threadId),
        listActionRequests(session.token, session.threadId),
      ]);
      dispatch({ type: "loaded", messages });
      dispatch({ type: "requests", requests });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        onExpired();
      }
      // Otherwise the next announcement or reconnect refreshes again.
    }
  }, [session.token, session.threadId, onExpired]);

  const follow = useCallback(
    async (pending: PendingMessage) => {
      running.current?.abort();
      const controller = new AbortController();
      running.current = controller;
      dispatch({
        type: "send",
        clientMessageId: pending.clientMessageId,
        content: pending.content,
      });
      try {
        const last = await runTurn(
          session.token,
          pending,
          {
            onEvent: (event) => dispatch({ type: "event", event }),
            onConnection: (connection) => dispatch({ type: "connection", connection }),
          },
          { signal: controller.signal, sleep: wait },
        );
        if (last.type === "turn.completed") {
          savePending(null);
          // The reply may have proposed or settled a request.
          void refresh();
        }
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          onExpired();
          return;
        }
        const rejected =
          error instanceof ApiError &&
          error.status < 500 &&
          error.status !== 429 &&
          error.code !== "turn_in_progress";
        if (rejected) {
          // Rejected for good (for example too long): retrying cannot help. A rate
          // limit (429) passes, so that message is kept for a retry with the same ID.
          savePending(null);
        }
        dispatch({ type: "failed", message: messageFor(error) });
      }
    },
    [session.token, onExpired, refresh, wait],
  );

  // Once per session: the transcript, then a message still waiting for its reply.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) {
      return;
    }
    started.current = true;
    Promise.all([
      listMessages(session.token, session.threadId),
      listActionRequests(session.token, session.threadId),
    ])
      .then(([messages, requests]) => {
        dispatch({ type: "loaded", messages });
        dispatch({ type: "requests", requests });
        const pending = loadPending(session.threadId);
        if (pending) {
          void follow(pending);
        }
      })
      .catch((error: unknown) => {
        if (error instanceof ApiError && error.status === 401) {
          onExpired();
          return;
        }
        dispatch({ type: "failed", message: "The conversation could not be loaded." });
      });
  }, [session, follow, onExpired]);

  useEffect(() => () => running.current?.abort(), []);

  // The browser knows first when the network is back.
  useEffect(() => {
    const online = () => wake.current();
    window.addEventListener("online", online);
    return () => window.removeEventListener("online", online);
  }, []);
  const reconnectNow = useCallback(() => wake.current(), []);

  // Live updates while the conversation is open.
  useEffect(() => {
    const controller = new AbortController();
    watchThread(session.token, session.threadId, () => void refresh(), {
      signal: controller.signal,
    }).catch((error: unknown) => {
      if (error instanceof ApiError && error.status === 401) {
        onExpired();
      }
    });
    return () => controller.abort();
  }, [session.token, session.threadId, refresh, onExpired]);

  // A waiting request runs out on the server without announcing it, so ask again just
  // after its deadline. Only a deadline still ahead is scheduled: with a browser clock
  // that runs early, the next answer from the server is then the last word.
  useEffect(() => {
    const now = Date.now();
    const deadlines = Object.values(state.requests)
      .filter((r) => r.status === "proposed" || r.status === "pending_approval")
      .map((r) => Date.parse(r.expires_at) - now)
      .filter((ms) => ms > 0);
    if (deadlines.length === 0) {
      return;
    }
    const timer = setTimeout(() => void refresh(), Math.min(...deadlines) + 1500);
    return () => clearTimeout(timer);
  }, [state.requests, refresh]);

  /** The Confirm or Decline button of a proposal. */
  const answer = useCallback(
    async (requestId: string, choice: "confirm" | "decline") => {
      try {
        const request = await answerActionRequest(
          session.token,
          session.threadId,
          requestId,
          choice,
        );
        dispatch({ type: "request", request });
        await refresh();
      } catch (error) {
        if (error instanceof ApiError && error.status === 401) {
          onExpired();
          return;
        }
        dispatch({ type: "failed", message: messageFor(error) });
        await refresh();
      }
    },
    [session.token, session.threadId, refresh, onExpired],
  );

  const send = useCallback(
    (content: string) => {
      const pending: PendingMessage = {
        threadId: session.threadId,
        clientMessageId: crypto.randomUUID(),
        content,
      };
      savePending(pending);
      void follow(pending);
    },
    [session.threadId, follow],
  );

  /** Sends the unanswered message again, with its original ID. */
  const retry = useCallback(() => {
    const pending = loadPending(session.threadId);
    if (pending) {
      void follow(pending);
    } else {
      dispatch({ type: "dismiss" });
    }
  }, [session.threadId, follow]);

  const canRetry = state.error !== null && loadPending(session.threadId) !== null;
  return {
    state,
    send,
    retry,
    reconnectNow,
    canRetry,
    answer,
    dismiss: () => dispatch({ type: "dismiss" }),
  };
}
