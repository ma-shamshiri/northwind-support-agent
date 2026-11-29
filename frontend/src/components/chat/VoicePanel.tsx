"use client";

import { type Participant, Room, RoomEvent, type RemoteTrack, Track } from "livekit-client";
import { useCallback, useEffect, useRef, useState } from "react";

import { Button } from "@/components/ui/Button";
import { Alert, Spinner } from "@/components/ui/Feedback";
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

import styles from "./VoicePanel.module.css";

type Phase = "idle" | "starting" | "live" | "ended";

// After this long without the assistant, say that it is missing rather than keep
// showing "Connecting" as if it were about to arrive.
export const NO_ASSISTANT_MS = 15_000;

const TITLES: Record<MicProblem, string> = {
  denied: "The microphone is blocked",
  no_device: "No microphone",
  unavailable: "No call",
};

/** Which picture goes with the status words; the words carry the meaning. */
function look(agent: AgentState, customerSpeaking: boolean): string {
  if (agent === "speaking") {
    return "speaking";
  }
  if (customerSpeaking) {
    return "customer";
  }
  return agent === "listening" || agent === "thinking" ? agent : "connecting";
}

/**
 * "Talk to us": a voice call on this conversation's thread (milestone E, ADR 0009).
 * The call's turns are stored in the thread like typed ones, so the chat shows them
 * when the thread changes; this panel shows the live transcript and who is speaking.
 */
export function VoicePanel({
  session,
  invite = false,
}: {
  session: StoredSession;
  /** Arrived with "Start and talk": point at the button. The microphone stays off. */
  invite?: boolean;
}) {
  const [phase, setPhase] = useState<Phase>("idle");
  const [problem, setProblem] = useState<MicProblem | null>(null);
  const [agent, setAgent] = useState<AgentState>("initializing");
  const [customerSpeaking, setCustomerSpeaking] = useState(false);
  const [lines, setLines] = useState<TranscriptLine[]>([]);
  const [missing, setMissing] = useState(false);
  const room = useRef<Room | null>(null);
  // Counts calls: a call that was ended while still starting must not come alive.
  const attempt = useRef(0);
  const talk = useRef<HTMLButtonElement>(null);
  const endButton = useRef<HTMLButtonElement>(null);
  const transcript = useRef<HTMLOListElement>(null);

  const end = useCallback(() => {
    attempt.current += 1;
    void room.current?.disconnect();
    room.current = null;
    setPhase("ended");
  }, []);

  useEffect(
    () => () => {
      attempt.current += 1;
      void room.current?.disconnect();
    },
    [],
  );

  useEffect(() => {
    if (invite) {
      talk.current?.focus();
    }
  }, [invite]);

  // Focus follows the control that replaced the one just pressed.
  const previous = useRef<Phase>("idle");
  useEffect(() => {
    if (phase === "starting") {
      endButton.current?.focus();
    } else if (phase === "ended" && previous.current !== "ended") {
      talk.current?.focus();
    }
    previous.current = phase;
  }, [phase]);

  const waiting = phase === "live" && agent === "initializing";
  useEffect(() => {
    if (!waiting) {
      return;
    }
    const timer = setTimeout(() => setMissing(true), NO_ASSISTANT_MS);
    return () => clearTimeout(timer);
  }, [waiting]);

  useEffect(() => {
    const list = transcript.current;
    if (list) {
      list.scrollTop = list.scrollHeight;
    }
  }, [lines]);

  async function start() {
    const mine = ++attempt.current;
    setProblem(null);
    setLines([]);
    setMissing(false);
    setAgent("initializing");
    setCustomerSpeaking(false);
    setPhase("starting");
    try {
      // The microphone first: if the customer refuses it, no call is started (and no
      // worker is dispatched). The test stream is closed; LiveKit opens its own.
      const probe = await navigator.mediaDevices.getUserMedia({ audio: true });
      probe.getTracks().forEach((track) => track.stop());
    } catch (error) {
      if (mine === attempt.current) {
        setProblem(micProblem(error));
        setPhase("idle");
      }
      return;
    }
    if (mine !== attempt.current) {
      return;
    }
    const next = new Room();
    try {
      const call = await startVoiceCall(session.token, session.threadId);
      if (mine !== attempt.current) {
        return;
      }
      listen(next, mine);
      await next.connect(call.url, call.token);
      if (mine !== attempt.current) {
        void next.disconnect();
        return;
      }
      room.current = next;
      await next.localParticipant.setMicrophoneEnabled(true);
      if (mine === attempt.current) {
        setPhase("live");
      }
    } catch {
      void next.disconnect();
      if (mine === attempt.current) {
        room.current = null;
        setProblem("unavailable");
        setPhase("idle");
      }
    }
  }

  function listen(next: Room, mine: number) {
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
    next.on(RoomEvent.Disconnected, () => {
      if (mine === attempt.current) {
        setPhase("ended");
      }
    });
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
    const picture = phase === "starting" ? "connecting" : look(agent, customerSpeaking);
    return (
      <section className={styles.call} aria-label="Voice call">
        <div className={styles.head}>
          <span className={`${styles.indicator} ${styles[picture]}`} aria-hidden="true">
            {picture === "connecting" ? (
              <Spinner />
            ) : (
              <>
                <i />
                <i />
                <i />
              </>
            )}
          </span>
          <p className={styles.state} role="status" aria-live="polite">
            {phase === "starting" ? "Starting the call…" : whoIsSpeaking(agent, customerSpeaking)}
          </p>
          <Button ref={endButton} variant="danger" onClick={end}>
            <Icon name="phoneEnd" />
            End call
          </Button>
        </div>
        {missing && waiting ? (
          <Alert tone="warning" role="alert" title="The assistant hasn't joined yet">
            You can keep waiting, or end the call and type your question instead.
          </Alert>
        ) : null}
        {/* Focusable so that it can be scrolled from the keyboard. */}
        <ol
          ref={transcript}
          className={styles.transcript}
          aria-label="Live transcript"
          tabIndex={0}
        >
          {lines.map((line) => (
            <li
              key={line.id}
              className={`${styles.line} ${line.speaker === "customer" ? styles.mine : ""} ${
                line.final ? "" : styles.interim
              }`}
            >
              <span className={styles.speaker}>
                {line.speaker === "customer" ? "You" : "Assistant"}
              </span>{" "}
              {line.text}
            </li>
          ))}
        </ol>
      </section>
    );
  }
  return (
    <section className={styles.idle} aria-label="Voice call">
      {problem ? (
        <Alert tone="danger" role="alert" title={TITLES[problem]}>
          {MIC_MESSAGES[problem]}
        </Alert>
      ) : null}
      <div className={styles.row}>
        <Button
          ref={talk}
          variant={invite && phase === "idle" ? "primary" : "secondary"}
          size="sm"
          onClick={() => void start()}
        >
          <Icon name="mic" />
          Talk to us
        </Button>
        {phase === "ended" ? (
          <p className={styles.note} role="status">
            The call has ended.
          </p>
        ) : invite && !problem ? (
          <p className={styles.note}>Your microphone stays off until you press it.</p>
        ) : null}
      </div>
    </section>
  );
}
