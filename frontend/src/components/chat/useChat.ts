"use client";

import { useCallback, useEffect, useReducer, useRef } from "react";

import { ApiError, listMessages } from "@/lib/api";
import { chatReducer, initialState } from "@/lib/chatState";
import { loadPending, savePending, type PendingMessage, type StoredSession } from "@/lib/session";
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
 */
export function useChat(session: StoredSession, onExpired: () => void) {
  const [state, dispatch] = useReducer(chatReducer, initialState);
  const running = useRef<AbortController | null>(null);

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
          { signal: controller.signal },
        );
        if (last.type === "turn.completed") {
          savePending(null);
        }
      } catch (error) {
        if (controller.signal.aborted) {
          return;
        }
        if (error instanceof ApiError && error.status === 401) {
          onExpired();
          return;
        }
        if (error instanceof ApiError && error.status < 500 && error.code !== "turn_in_progress") {
          // Rejected for good (for example too long): retrying cannot help.
          savePending(null);
        }
        dispatch({ type: "failed", message: messageFor(error) });
      }
    },
    [session.token, onExpired],
  );

  // Once per session: the transcript, then a message still waiting for its reply.
  const started = useRef(false);
  useEffect(() => {
    if (started.current) {
      return;
    }
    started.current = true;
    listMessages(session.token, session.threadId)
      .then((messages) => {
        dispatch({ type: "loaded", messages });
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
  return { state, send, retry, canRetry, dismiss: () => dispatch({ type: "dismiss" }) };
}
