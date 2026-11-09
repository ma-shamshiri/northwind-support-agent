"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { ApiError, createDemoSession, createThread } from "@/lib/api";
import { saveSession } from "@/lib/session";

import styles from "./StartChat.module.css";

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

export function StartChat() {
  const router = useRouter();
  const [scenario, setScenario] = useState<string>("");
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function start(event: FormEvent) {
    event.preventDefault();
    setStarting(true);
    setError(null);
    try {
      const session = await createDemoSession(scenario || null);
      const thread = await createThread(session.token);
      saveSession({ token: session.token, threadId: thread.id, expiresAt: session.expires_at });
      router.push("/chat");
    } catch (caught) {
      setError(
        caught instanceof ApiError
          ? caught.message
          : "The support service can't be reached right now. Please try again in a moment.",
      );
      setStarting(false);
    }
  }

  return (
    <form className={styles.form} onSubmit={start}>
      <fieldset className={styles.choices} disabled={starting}>
        <legend className={styles.legend}>What would you like help with?</legend>
        {SCENARIOS.map((option) => (
          <label key={option.id || "random"} className={styles.choice}>
            <input
              type="radio"
              name="scenario"
              value={option.id}
              checked={scenario === option.id}
              onChange={() => setScenario(option.id)}
            />
            <span className={styles.choiceText}>
              <span className={styles.choiceLabel}>{option.label}</span>
              <span className={styles.choiceDetail}>{option.detail}</span>
            </span>
          </label>
        ))}
      </fieldset>
      {error ? (
        <p className={styles.error} role="alert">
          {error}
        </p>
      ) : null}
      <button className={styles.start} type="submit" disabled={starting}>
        {starting ? "Preparing your account…" : "Start a chat"}
      </button>
    </form>
  );
}
