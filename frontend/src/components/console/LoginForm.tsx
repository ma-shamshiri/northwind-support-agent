"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { login, saveOperator } from "@/lib/operator";

import styles from "./Console.module.css";
import { ConsoleShell } from "./ConsoleShell";

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      saveOperator(await login(email.trim(), password));
      router.replace("/console");
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Sign-in failed.");
    } finally {
      setSending(false);
    }
  }

  return (
    <ConsoleShell session={null}>
      <form className={styles.form} onSubmit={(e) => void submit(e)}>
        <h1 className={styles.title}>Operator sign-in</h1>
        <p className={styles.lead}>Review and decide requests that need a colleague.</p>
        {error ? (
          <p className={styles.error} role="alert">
            {error}
          </p>
        ) : null}
        <label>
          Email
          <input
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </label>
        <label>
          Password
          <input
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
        </label>
        <button className={styles.submit} type="submit" disabled={sending}>
          {sending ? "Signing in…" : "Sign in"}
        </button>
      </form>
    </ConsoleShell>
  );
}
