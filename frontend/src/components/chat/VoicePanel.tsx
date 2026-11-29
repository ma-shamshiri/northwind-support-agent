"use client";

import { type Participant, Room, RoomEvent, type RemoteTrack, Track } from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Icon } from "@/components/ui/Icon";
import { startVoiceCall } from "@/lib/api";
import type { StoredSession } from "@/lib/session";
import {
  type AgentState,
  addSegment,
  MIC_MESSAGES,
  type MicProblem,
  micProblem,
  type TranscriptLine,
  whoIsSpeaking,
} from "@/lib/voice";

import styles from "./Chat.module.css";

type Phase = "idle" | "starting" | "live" | "ended";

/**
 * "Talk to us": a voice call on this conversation's thread (milestone E, ADR 0009).
 * The call's turns are stored in the thread like typed ones, so the chat shows them
 * when the thread changes; this panel shows the live transcript and who is speaking.
 */
export function VoicePanel({ session }: { session: StoredSession }) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [problem, setProblem] = useState<MicProblem | null>(null);
  const [agent, setAgent] = useState<AgentState>("initializing");
  const [customerSpeaking, setCustomerSpeaking] = useState(false);
  const [lines, setLines] = useState<TranscriptLine[]>([]);
  const room = useRef<Room | null>(null);

  const end = useCallback(() => {
    void room.current?.disconnect();
    room.current = null;
    setPhase("ended");
  }, []);

  useEffect(() => () => void room.current?.disconnect(), []);

  async function start() {
    setProblem(null);
    setLines([]);
    setPhase("starting");
    try {
      // The microphone first: if the customer refuses it, no call is started (and no
      // worker is dispatched). The test stream is closed; LiveKit opens its own.
      const probe = await navigator.mediaDevices.getUserMedia({ audio: true });
      probe.getTracks().forEach((track) => track.stop());
    } catch (error) {
      setProblem(micProblem(error));
      setPhase("idle");
      return;
    }
    const next = new Room();
    try {
      const call = await startVoiceCall(session.token, session.threadId);
      listen(next);
      await next.connect(call.url, call.token);
      await next.localParticipant.setMicrophoneEnabled(true);
      room.current = next;
      setPhase("live");
    } catch {
      void next.disconnect();
      setProblem("unavailable");
      setPhase("idle");
    }
  }

  function listen(next: Room) {
    next.on(RoomEvent.TrackSubscribed, (track: RemoteTrack) => {
      if (track.kind === Track.Kind.Audio) {
        document.body.appendChild(track.attach());
      }
    });
    next.on(RoomEvent.ActiveSpeakersChanged, (speakers: Participant[]) => {
      setCustomerSpeaking(speakers.some((s) => s.identity === next.localParticipant.identity));
    });
    next.on(RoomEvent.ParticipantAttributesChanged, (_changed, participant: Participant) => {
      const state = participant.attributes["lk.agent.state"];
      if (state) {
        setAgent(state);
      }
    });
    next.on(RoomEvent.Disconnected, () => setPhase("ended"));
    next.registerTextStreamHandler("lk.transcription", async (reader, from) => {
      let text: string;
      try {
        text = await reader.readAll();
      } catch {
        return; // the stream broke off: the stored thread has the record
      }
      const attributes = reader.info.attributes ?? {};
      setLines((current) =>
        addSegment(current, {
          id: attributes["lk.segment_id"] ?? reader.info.id,
          speaker: from.identity === next.localParticipant.identity ? "customer" : "assistant",
          text,
          final: attributes["lk.transcription_final"] === "true",
        }),
      );
    });
  }

  if (phase === "live" || phase === "starting") {
    return (
      <section className={styles.voice} aria-label="Voice call">
        <p className={styles.voiceStatus} role="status" aria-live="polite">
          {phase === "starting" ? "Starting the call…" : whoIsSpeaking(agent, customerSpeaking)}
        </p>
        <ol className={styles.voiceTranscript} aria-label="Live transcript">
          {lines.map((line) => (
            <li key={line.id} className={line.final ? undefined : styles.voiceInterim}>
              <span className={styles.voiceSpeaker}>
                {line.speaker === "customer" ? "You" : "Assistant"}
              </span>{" "}
              {line.text}
            </li>
          ))}
        </ol>
        <Button variant="secondary" size="sm" onClick={end}>
          End call
        </Button>
      </section>
    );
  }
  return (
    <section className={styles.voice} aria-label="Voice call">
      <Button variant="secondary" size="sm" onClick={() => void start()}>
        <Icon name="mic" />
        Talk to us
      </Button>
      {phase === "ended" && <p className={styles.voiceStatus}>The call has ended.</p>}
      {problem && (
        <p className={styles.voiceProblem} role="alert">
          {MIC_MESSAGES[problem]}
        </p>
      )}
    </section>
  );
}
