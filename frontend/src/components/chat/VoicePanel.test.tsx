import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const room = vi.hoisted(() => ({
  connect: vi.fn(async () => undefined),
  disconnect: vi.fn(async () => undefined),
  on: vi.fn(),
  registerTextStreamHandler: vi.fn(),
  localParticipant: { identity: "customer-1", setMicrophoneEnabled: vi.fn(async () => undefined) },
}));

vi.mock("livekit-client", () => ({
  Room: vi.fn(function Room() {
    return room;
  }),
  RoomEvent: {
    TrackSubscribed: "trackSubscribed",
    ActiveSpeakersChanged: "activeSpeakersChanged",
    ParticipantAttributesChanged: "participantAttributesChanged",
    Disconnected: "disconnected",
  },
  Track: { Kind: { Audio: "audio" } },
}));

const startVoiceCall = vi.hoisted(() => vi.fn());
vi.mock("@/lib/api", () => ({ startVoiceCall }));

import { NO_ASSISTANT_MS, VoicePanel } from "./VoicePanel";

const session = { token: "t", threadId: "thread-1" } as never;

function microphone(result: "ok" | string) {
  const getUserMedia = vi.fn(async () => {
    if (result !== "ok") {
      const error = new Error("refused");
      error.name = result;
      throw error;
    }
    return { getTracks: () => [{ stop: vi.fn() }] };
  });
  Object.defineProperty(navigator, "mediaDevices", { value: { getUserMedia }, configurable: true });
}

describe("VoicePanel", () => {
  beforeEach(() => {
    startVoiceCall.mockResolvedValue({ room: "r", url: "ws://lk", token: "join", expires_at: "" });
  });
  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
  });

  it("starts no call when the microphone is refused, and says how to allow it", async () => {
    microphone("NotAllowedError");
    render(<VoicePanel session={session} />);

    fireEvent.click(screen.getByRole("button", { name: "Talk to us" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Microphone access is blocked");
    expect(startVoiceCall).not.toHaveBeenCalled();
  });

  it("joins the call's room with its token and shows who is speaking", async () => {
    microphone("ok");
    render(<VoicePanel session={session} />);

    fireEvent.click(screen.getByRole("button", { name: "Talk to us" }));

    await waitFor(() => expect(room.connect).toHaveBeenCalledWith("ws://lk", "join"));
    expect(startVoiceCall).toHaveBeenCalledWith("t", "thread-1");
    expect((await screen.findByRole("status")).textContent).toContain("Connecting");
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    expect(room.disconnect).toHaveBeenCalled();
    expect(await screen.findByText("The call has ended.")).toBeTruthy();
  });

  it("says so when the call cannot start", async () => {
    microphone("ok");
    startVoiceCall.mockRejectedValue(new Error("503"));
    render(<VoicePanel session={session} />);

    fireEvent.click(screen.getByRole("button", { name: "Talk to us" }));

    expect((await screen.findByRole("alert")).textContent).toContain("The call could not start");
  });

  it("says when the assistant has not joined, and stops saying it once the call ends", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    microphone("ok");
    render(<VoicePanel session={session} />);

    fireEvent.click(screen.getByRole("button", { name: "Talk to us" }));
    await waitFor(() => expect(room.localParticipant.setMicrophoneEnabled).toHaveBeenCalled());
    expect(screen.queryByRole("alert")).toBeNull();
    await act(() => vi.advanceTimersByTimeAsync(NO_ASSISTANT_MS));
    expect(screen.getByRole("alert").textContent).toContain("hasn't joined yet");
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    expect(screen.queryByRole("alert")).toBeNull();
    vi.useRealTimers();
  });

  it("does not come alive when ended while still starting", async () => {
    microphone("ok");
    let answer: (call: object) => void = () => undefined;
    startVoiceCall.mockReturnValue(new Promise((resolve) => (answer = resolve)));
    render(<VoicePanel session={session} />);

    fireEvent.click(screen.getByRole("button", { name: "Talk to us" }));
    await waitFor(() => expect(startVoiceCall).toHaveBeenCalled());
    fireEvent.click(screen.getByRole("button", { name: "End call" }));
    await act(async () => answer({ room: "r", url: "ws://lk", token: "join", expires_at: "" }));

    expect(room.connect).not.toHaveBeenCalled();
    expect(screen.getByText("The call has ended.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "End call" })).toBeNull();
  });

  it("only points at the button when invited to talk", () => {
    microphone("ok");
    render(<VoicePanel session={session} invite />);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Talk to us" }));
    expect(startVoiceCall).not.toHaveBeenCalled();
    expect(screen.getByText("Your microphone stays off until you press it.")).toBeTruthy();
  });
});
