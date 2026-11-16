import { describe, expect, it } from "vitest";

import { addSegment, heardParts, micProblem, whoIsSpeaking } from "./voice";

function named(name: string): Error {
  const error = new Error("x");
  error.name = name;
  return error;
}

describe("micProblem", () => {
  it("tells a refusal from a missing device from anything else", () => {
    expect(micProblem(named("NotAllowedError"))).toBe("denied");
    expect(micProblem(named("NotFoundError"))).toBe("no_device");
    expect(micProblem(named("AbortError"))).toBe("unavailable");
    expect(micProblem("odd")).toBe("unavailable");
  });
});

describe("addSegment", () => {
  it("replaces a segment's interim text with its final text", () => {
    const interim = { id: "s1", speaker: "customer" as const, text: "my bill", final: false };
    const final = { ...interim, text: "My bill is high.", final: true };
    const other = { id: "s2", speaker: "assistant" as const, text: "Let me check.", final: true };

    expect(addSegment(addSegment(addSegment([], interim), other), final)).toEqual([final, other]);
  });
});

describe("whoIsSpeaking", () => {
  it("names who is speaking, the assistant first", () => {
    expect(whoIsSpeaking("speaking", true)).toBe("Assistant is speaking");
    expect(whoIsSpeaking("listening", true)).toBe("You are speaking");
    expect(whoIsSpeaking("thinking", false)).toBe("Assistant is thinking");
    expect(whoIsSpeaking("listening", false)).toBe("Listening");
  });
});

describe("heardParts", () => {
  const reply = {
    role: "assistant",
    channel: "voice",
    content: "I can add a credit. To confirm: five dollars. Please say yes.",
  };

  it("splits an interrupted spoken reply at what was heard", () => {
    expect(heardParts({ ...reply, spoken_content: "I can add a credit.", interrupted: true })).toEqual(
      { heard: "I can add a credit.", notHeard: "To confirm: five dollars. Please say yes." },
    );
  });

  it("marks an unreported spoken reply as not heard", () => {
    expect(heardParts({ ...reply, spoken_content: null, interrupted: null })?.heard).toBe("");
  });

  it("leaves typed messages and replies heard in full alone", () => {
    expect(heardParts({ ...reply, channel: "text" })).toBeNull();
    expect(heardParts({ ...reply, spoken_content: reply.content, interrupted: false })).toBeNull();
  });
});
