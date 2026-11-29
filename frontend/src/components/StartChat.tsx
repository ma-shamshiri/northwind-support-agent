"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState, useSyncExternalStore } from "react";

import { ApiError, createDemoSession, createThread } from "@/lib/api";
import { saveSession } from "@/lib/session";

import styles from "./StartChat.module.css";
import { Button } from "./ui/Button";
import { Alert } from "./ui/Feedback";
import { RadioCard } from "./ui/Field";
import { Icon } from "./ui/Icon";
import { Card } from "./ui/Layout";

/** The backoffice's sandbox scenarios, in a customer's words. */
export const SCENARIOS = [
  { id: "", label: "Surprise me", detail: "A random account" },
  {
    id: "evening_disconnects",
    label: "My internet drops every evening",
    detail: "Short disconnects at night for two weeks",
  },
  { id: "area_outage", label: "There's an outage in my area", detail: "A known local outage" },
  {
    id: "billing_question",
    label: "A question about my bill",
    detail: "A one-off charge on the latest invoice",
  },
  {
    id: "near_credit_limit",
    label: "I've had several credits lately",
    detail: "Close to the monthly credit limit",
  },
] as const;

// The address changes only with a navigation, which renders the page anew.
const noSubscription = () => () => undefined;

export function StartChat() {
  const router = useRouter();
  const [scenario, setScenario] = useState<string>("");
  const [starting, setStarting] = useState<"chat" | "talk" | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Set by the chat when it sends someone back here (a rejected or expired session).
  const ended = useSyncExternalStore(
    noSubscription,
    () => new URLSearchParams(window.location.search).has("expired"),
    () => false,
  );

  async function start(how: "chat" | "talk") {
    setStarting(how);
    setError(null);
    try {
      const session = await createDemoSession(scenario || null);
      const thread = await createThread(session.token);
      saveSession({ token: session.token, threadId: thread.id, expiresAt: session.expires_at });
      // "talk" only brings the call button into focus; the microphone opens when the
      // customer presses it there.
      router.push(how === "talk" ? "/chat?talk=1" : "/chat");
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : "The support service can't be reached right now. Please try again in a moment.",
      );
      setStarting(null);
    }
  }

  function submit(event: FormEvent) {
    event.preventDefault();
    void start("chat");
  }

  return (
    <Card className={styles.card}>
      {ended ? (
        <Alert tone="info" title="Your demo session has ended" role="status">
          Start a new one to continue; the earlier conversation can&apos;t be reopened.
        </Alert>
      ) : null}
      <form className={styles.form} onSubmit={submit}>
        <fieldset className={styles.choices} disabled={starting !== null}>
          <legend className={styles.legend}>What would you like help with?</legend>
          {SCENARIOS.map((option) => (
            <RadioCard
              key={option.id || "random"}
              name="scenario"
              value={option.id}
              checked={scenario === option.id}
              onChange={() => setScenario(option.id)}
              label={option.label}
              detail={<span className={styles.detail}>{option.detail}</span>}
            />
          ))}
        </fieldset>
        {error ? (
          <Alert tone="danger" role="alert">
            {error}
          </Alert>
        ) : null}
        <div className={styles.actions}>
          <Button
            type="submit"
            size="lg"
            block
            loading={starting === "chat"}
            disabled={starting !== null}
          >
            {starting === "chat" ? "Preparing your account…" : "Start a demo chat"}
          </Button>
          <Button
            variant="ghost"
            block
            loading={starting === "talk"}
            disabled={starting !== null}
            onClick={() => void start("talk")}
          >
            {starting === "talk" ? null : <Icon name="mic" />}
            {starting === "talk" ? "Preparing your account…" : "Start and talk"}
          </Button>
        </div>
      </form>
    </Card>
  );
}
