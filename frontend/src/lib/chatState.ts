/**
 * The chat's state and how each turn event changes it.
 *
 * While a turn runs, the assistant's reply is a draft built from events: activity
 * labels, text deltas, citations. When the turn completes, the stored messages from
 * `turn.completed` replace the draft; they are the record, and may differ from the
 * draft (an apology when the reply was invalid, or an earlier interrupted turn's
 * outcome shown first). `turn.restarted` means another server process took the turn
 * over and starts again, so the draft is cleared.
 */

import type { Citation, Message, TurnEvent } from "./api";

export interface Draft {
  turnId: string | null;
  attempt: number;
  text: string;
  activity: string | null;
  citations: Citation[];
}

export type Connection = "idle" | "sending" | "streaming" | "reconnecting";

export interface ChatState {
  messages: Message[];
  /** The customer's message being answered, shown before the server confirms it. */
  outgoing: { clientMessageId: string; content: string } | null;
  draft: Draft | null;
  connection: Connection;
  error: string | null;
}

export type ChatAction =
  | { type: "loaded"; messages: Message[] }
  | { type: "send"; clientMessageId: string; content: string }
  | { type: "event"; event: TurnEvent }
  | { type: "connection"; connection: Connection }
  | { type: "failed"; message: string }
  | { type: "dismiss" };

export const initialState: ChatState = {
  messages: [],
  outgoing: null,
  draft: null,
  connection: "idle",
  error: null,
};

function emptyDraft(turnId: string | null, attempt: number): Draft {
  return { turnId, attempt, text: "", activity: null, citations: [] };
}

function withMessages(existing: Message[], added: Message[]): Message[] {
  const ids = new Set(existing.map((m) => m.id));
  return [...existing, ...added.filter((m) => !ids.has(m.id))];
}

/** The outgoing message as a local message, until a reload loads the stored one. */
function localCopy(outgoing: NonNullable<ChatState["outgoing"]>, threadId: string): Message {
  return {
    id: `local-${outgoing.clientMessageId}`,
    thread_id: threadId,
    role: "user",
    content: outgoing.content,
    client_message_id: outgoing.clientMessageId,
    created_at: new Date().toISOString(),
    kind: null,
    citations: null,
  };
}

function onEvent(state: ChatState, event: TurnEvent): ChatState {
  const draft = state.draft ?? emptyDraft(event.turn_id, event.attempt);
  if (event.attempt < draft.attempt) {
    // From a process that lost the turn; the server drops these too.
    return state;
  }
  switch (event.type) {
    case "turn.started":
      return { ...state, draft: emptyDraft(event.turn_id, event.attempt) };
    case "turn.restarted":
      return { ...state, draft: emptyDraft(event.turn_id, event.attempt) };
    case "tool.activity":
      return { ...state, draft: { ...draft, attempt: event.attempt, activity: event.label } };
    case "reply.delta":
      return {
        ...state,
        draft: { ...draft, attempt: event.attempt, activity: null, text: draft.text + event.text },
      };
    case "reply.citations":
      return { ...state, draft: { ...draft, citations: event.citations } };
    case "turn.completed": {
      const sent = state.outgoing;
      const thread = event.replies[0]?.thread_id ?? state.messages[0]?.thread_id ?? "";
      const alreadyShown = sent
        ? state.messages.some((m) => m.client_message_id === sent.clientMessageId)
        : true;
      const userMessage = sent && !alreadyShown ? [localCopy(sent, thread)] : [];
      return {
        ...state,
        messages: withMessages(state.messages, [...userMessage, ...event.replies]),
        outgoing: null,
        draft: null,
        connection: "idle",
      };
    }
    case "error":
      return { ...state, draft: null, connection: "idle", error: event.message };
  }
}

export function chatReducer(state: ChatState, action: ChatAction): ChatState {
  switch (action.type) {
    case "loaded":
      // The outgoing message may already be among them (a reload mid-turn);
      // `visibleOutgoing` then hides the local copy.
      return { ...state, messages: action.messages };
    case "send":
      return {
        ...state,
        outgoing: { clientMessageId: action.clientMessageId, content: action.content },
        draft: null,
        connection: "sending",
        error: null,
      };
    case "event":
      return onEvent(state, action.event);
    case "connection":
      return { ...state, connection: action.connection };
    case "failed":
      return { ...state, draft: null, connection: "idle", error: action.message };
    case "dismiss":
      return { ...state, error: null };
  }
}

/** True while the assistant is answering: the composer waits. */
export function busy(state: ChatState): boolean {
  return state.connection !== "idle";
}

/** The outgoing message, unless the server's copy is already in the transcript. */
export function visibleOutgoing(state: ChatState): ChatState["outgoing"] {
  const outgoing = state.outgoing;
  if (!outgoing) {
    return null;
  }
  return state.messages.some((m) => m.client_message_id === outgoing.clientMessageId)
    ? null
    : outgoing;
}
