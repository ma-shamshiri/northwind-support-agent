import { describe, expect, it } from "vitest";

import type { ActionRequest, Message, TurnEvent } from "./api";
import { answerable, chatReducer, initialState, visibleOutgoing, type ChatState } from "./chatState";

const base = { turn_id: "tu", attempt: 1 };

function reply(content: string, kind: Message["kind"] = "answer"): Message {
  return {
    id: `m-${content}`,
    thread_id: "th",
    role: "assistant",
    content,
    client_message_id: null,
    created_at: "2026-11-09T10:00:00Z",
    kind,
    citations: null,
  };
}

function apply(state: ChatState, ...events: TurnEvent[]): ChatState {
  return events.reduce((s, event) => chatReducer(s, { type: "event", event }), state);
}

const sending = chatReducer(initialState, { type: "send", clientMessageId: "c1", content: "Hi" });

describe("chatReducer", () => {
  it("builds a draft from activity and text, then replaces it with the stored reply", () => {
    let state = apply(
      sending,
      { type: "turn.started", ...base, thread_id: "th", user_message_id: "u" },
      { type: "tool.activity", ...base, label: "Checking your account" },
    );
    expect(state.draft?.activity).toBe("Checking your account");
    state = apply(
      state,
      { type: "reply.delta", ...base, text: "Hello " },
      { type: "reply.delta", ...base, text: "there." },
    );
    expect(state.draft).toMatchObject({ text: "Hello there.", activity: null });

    state = apply(state, {
      type: "turn.completed",
      ...base,
      status: "completed",
      replies: [reply("Hello there.")],
    });
    expect(state.draft).toBeNull();
    expect(state.outgoing).toBeNull();
    expect(state.connection).toBe("idle");
    expect(state.messages.map((m) => [m.role, m.content])).toEqual([
      ["user", "Hi"],
      ["assistant", "Hello there."],
    ]);
  });

  it("starts the draft again when another process takes the turn over", () => {
    const state = apply(
      sending,
      { type: "reply.delta", ...base, text: "Half a rep" },
      { type: "turn.restarted", turn_id: "tu", attempt: 2, reason: "takeover" },
      // A late event of the old attempt is ignored.
      { type: "reply.delta", ...base, text: "ly" },
      { type: "reply.delta", turn_id: "tu", attempt: 2, text: "A new reply" },
    );
    expect(state.draft).toMatchObject({ attempt: 2, text: "A new reply" });
  });

  it("shows the stored messages, not the draft, when they differ", () => {
    const state = apply(
      sending,
      { type: "reply.delta", ...base, text: "Something invalid" },
      {
        type: "turn.completed",
        ...base,
        status: "failed",
        replies: [reply("Sorry, something went wrong.", "apology")],
      },
    );
    expect(state.messages.at(-1)?.content).toBe("Sorry, something went wrong.");
  });

  it("does not show the customer's message twice after a reload", () => {
    const stored: Message = { ...reply("Hi"), id: "u1", role: "user", client_message_id: "c1" };
    const reloaded = chatReducer(sending, { type: "loaded", messages: [stored] });
    expect(visibleOutgoing(reloaded)).toBeNull();
    const done = apply(reloaded, {
      type: "turn.completed",
      ...base,
      status: "completed",
      replies: [reply("Hello.")],
    });
    expect(done.messages.map((m) => m.id)).toEqual(["u1", "m-Hello."]);
  });

  it("ends the turn with an error message", () => {
    const state = apply(sending, { type: "error", ...base, code: "x", message: "Reload, please." });
    expect(state).toMatchObject({ draft: null, connection: "idle", error: "Reload, please." });
  });
});

function proposal(id: string, createdAt: string, status: ActionRequest["status"]): ActionRequest {
  return {
    id,
    thread_id: "th",
    action: "issue_credit",
    summary: "A credit",
    status,
    expires_at: "2026-11-09T11:00:00Z",
    created_at: createdAt,
    updated_at: createdAt,
    decision_note: null,
  };
}

describe("action requests", () => {
  it("only the newest proposal still waiting can be answered", () => {
    let state = chatReducer(initialState, {
      type: "requests",
      requests: [
        proposal("old", "2026-11-09T10:00:00Z", "cancelled"),
        proposal("new", "2026-11-09T10:05:00Z", "proposed"),
      ],
    });
    expect(answerable(state)).toBe("new");
    state = chatReducer(state, {
      type: "request",
      request: proposal("new", "2026-11-09T10:05:00Z", "pending_approval"),
    });
    expect(answerable(state)).toBeNull();
  });

  it("a reload that left before the turn ended keeps the turn's reply", () => {
    const shown = chatReducer(initialState, { type: "loaded", messages: [reply("First")] });
    const later = { ...reply("Second"), created_at: "2026-11-09T10:00:05Z" };
    const withReply = { ...shown, messages: [...shown.messages, later] };
    const stale = chatReducer(withReply, { type: "loaded", messages: [reply("First")] });
    expect(stale.messages.map((m) => m.content)).toEqual(["First", "Second"]);
  });
});
