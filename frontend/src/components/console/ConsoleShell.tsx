"use client";

import { useRouter } from "next/navigation";
import type { ReactNode } from "react";

import { Button } from "@/components/ui/Button";
import { TopBar } from "@/components/ui/Layout";
import { logout, type OperatorSession, saveOperator } from "@/lib/operator";

import styles from "./ConsoleShell.module.css";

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
    <>
      <div className={styles.top}>
        <TopBar subtitle="Operator console" home={session ? "/console" : "/"}>
          {session ? (
            <>
              <span className={styles.who}>{session.email}</span>
              <Button variant="secondary" size="sm" onClick={() => void signOut()}>
                Sign out
              </Button>
            </>
          ) : null}
        </TopBar>
      </div>
      <main className={styles.main}>{children}</main>
    </>
  );
}
