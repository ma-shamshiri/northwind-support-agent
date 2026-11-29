"use client";

import { useRouter } from "next/navigation";
import { type FormEvent, useState, useSyncExternalStore } from "react";

import { Button } from "@/components/ui/Button";
import { Alert } from "@/components/ui/Feedback";
import { TextField } from "@/components/ui/Field";
import { Card } from "@/components/ui/Layout";
import { login, saveOperator } from "@/lib/operator";

import { ConsoleShell } from "./ConsoleShell";
import styles from "./LoginForm.module.css";
import { problem } from "./problem";

// The address changes only with a navigation, which renders the page anew.
const noSubscription = () => () => undefined;

export function LoginForm() {
  const router = useRouter();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [sending, setSending] = useState(false);
  const ended = useSyncExternalStore(
    noSubscription,
    () => new URLSearchParams(window.location.search).has("ended"),
    () => false,
  );

  async function submit(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    setError(null);
    try {
      saveOperator(await login(email.trim(), password));
      router.replace("/console");
    } catch (failure) {
      setError(problem(failure));
    } finally {
      setSending(false);
    }
  }

  return (
    <ConsoleShell session={null}>
      <Card className={styles.card}>
        <h1 className={styles.title}>Operator sign-in</h1>
        <p className={styles.lead}>Review and decide requests that need a colleague.</p>
        {ended && !error ? (
          <Alert tone="info" title="Your operator session has ended" role="status">
            Sign in again to continue.
          </Alert>
        ) : null}
        <form className={styles.form} onSubmit={(e) => void submit(e)}>
          {error ? (
            <Alert tone="danger" role="alert">
              {error}
            </Alert>
          ) : null}
          <TextField
            label="Email"
            type="email"
            autoComplete="username"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
          <TextField
            label="Password"
            type="password"
            autoComplete="current-password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            required
          />
          <Button type="submit" block loading={sending}>
            {sending ? "Signing in…" : "Sign in"}
          </Button>
        </form>
        <p className={styles.note}>
          Operator accounts are created by an administrator from the command line.
        </p>
      </Card>
    </ConsoleShell>
  );
}
