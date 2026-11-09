"use client";

import { useRouter } from "next/navigation";
import type { ReactNode } from "react";

import { Brand } from "@/components/Brand";
import { logout, type OperatorSession, saveOperator } from "@/lib/operator";

import styles from "./Console.module.css";

export function ConsoleShell({
  session,
  children,
}: {
  session: OperatorSession | null;
  children: ReactNode;
}) {
  const router = useRouter();

  async function signOut() {
    if (session) {
      await logout(session.token).catch(() => undefined);
    }
    saveOperator(null);
    router.replace("/console/login");
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <Brand subtitle="Operator console" />
        {session ? (
          <div className={styles.who}>
            <span>{session.email}</span>
            <button className={styles.button} type="button" onClick={() => void signOut()}>
              Sign out
            </button>
          </div>
        ) : null}
      </header>
      <main className={styles.main}>{children}</main>
    </div>
  );
}
