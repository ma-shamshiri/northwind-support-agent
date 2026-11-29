import type { ReactNode } from "react";

import styles from "./Notice.module.css";
import { TopBar } from "./ui/Layout";

/** A whole page with one thing to say and a way on: not found, or something broke. */
export function Notice({ title, children }: { title: string; children: ReactNode }) {
  return (
    <>
      <TopBar subtitle="Support" home="/" demo />
      <main className={styles.main}>
        <h1 className={styles.title}>{title}</h1>
        {children}
      </main>
    </>
  );
}
