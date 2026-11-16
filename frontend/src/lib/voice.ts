/**
 * Voice calls in the browser (milestone E, ADR 0009): the parts that are plain logic,
 * kept apart from LiveKit so they can be tested without a microphone.
 */

export type MicProblem = "denied" | "no_device" | "unavailable";

/** Why the microphone could not be opened, from the browser's error. */
export function micProblem(error: unknown): MicProblem {
  const name = error instanceof Error ? error.name : "";
  if (name === "NotAllowedError" || name === "SecurityError") {
    return "denied";
  }
  if (name === "NotFoundError" || name === "OverconstrainedError") {
    return "no_device";
  }
  return "unavailable";
}

export const MIC_MESSAGES: Record<MicProblem, string> = {
  denied:
    "Microphone access is blocked. Allow it in your browser's site settings, then try again.",
  no_device: "No microphone was found. Connect one, or keep chatting by text.",
  unavailable: "The call could not start. Please try again, or keep chatting by text.",
};

export type Speaker = "customer" | "assistant";

export interface TranscriptLine {
  id: string;
  speaker: Speaker;
  text: string;
  final: boolean;
}

/**
 * Adds a transcript segment: a segment arrives as interim text and then as its final
 * text with the same ID, which replaces it rather than adding a line.
 */
export function addSegment(lines: TranscriptLine[], segment: TranscriptLine): TranscriptLine[] {
  const index = lines.findIndex((line) => line.id === segment.id);
  if (index === -1) {
    return [...lines, segment];
  }
  const next = lines.slice();
  next[index] = segment;
  return next;
}

/** LiveKit's agent state attribute (`lk.agent.state`), for the indicator. */
export type AgentState = "initializing" | "listening" | "thinking" | "speaking" | string;

export function whoIsSpeaking(agent: AgentState, customerSpeaking: boolean): string {
  if (agent === "speaking") {
    return "Assistant is speaking";
  }
  if (customerSpeaking) {
    return "You are speaking";
  }
  if (agent === "thinking") {
    return "Assistant is thinking";
  }
  if (agent === "listening") {
    return "Listening";
  }
  return "Connecting";
}

/** What the customer heard of a spoken reply, and the rest, for the console. */
export interface HeardParts {
  heard: string;
  notHeard: string;
}

/**
 * Splits a spoken reply the customer talked over (or that was never reported as
 * played) into the part they heard and the rest. None for other messages. The heard
 * part is stored with spacing normalised, so the split follows the words.
 */
export function heardParts(message: {
  role: string;
  channel?: string;
  content: string;
  spoken_content?: string | null;
  interrupted?: boolean | null;
}): HeardParts | null {
  if (message.role !== "assistant" || message.channel !== "voice") {
    return null;
  }
  if (message.interrupted === false) {
    return null;
  }
  const words = message.content.split(/\s+/).filter(Boolean);
  const heardCount = (message.spoken_content ?? "").split(/\s+/).filter(Boolean).length;
  return {
    heard: words.slice(0, heardCount).join(" "),
    notHeard: words.slice(heardCount).join(" "),
  };
}
