"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { duration, listQueue, type OperatorRequest, RULES } from "@/lib/operator";

import styles from "./Console.module.css";
import { ConsoleShell } from "./ConsoleShell";
import { useOperator } from "./useOperator";

// The queue has no push channel; a short poll keeps it current while it is open.
const REFRESH_MS = 10_000;

export function Queue() {
  const { session, handle } = useOperator();
  const [items, setItems] = useState<OperatorRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!session) {
      return;
    }
    let active = true;
    const load = () =>
      listQueue(session.token)
        .then((loaded) => {
          if (active) {
            setItems(loaded);
            setError(null);
          }
        })
        .catch((failure: unknown) => {
          if (active) {
            setError(handle(failure));
          }
        });
    void load();
    const timer = setInterval(() => void load(), REFRESH_MS);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, [session, handle]);

  if (!session) {
    return null;
  }
  return (
    <ConsoleShell session={session}>
      <h1 className={styles.title}>Waiting for approval</h1>
      <p className={styles.lead}>
        Requests customers have confirmed that policy holds for a colleague. Newest first.
      </p>
      {error ? (
        <p className={styles.error} role="alert">
          {error}
        </p>
      ) : null}
      {items === null ? null : items.length === 0 ? (
        <p className={`${styles.panel} ${styles.empty}`}>Nothing is waiting for a decision.</p>
      ) : (
        <ul className={styles.queue} aria-label="Approval queue">
          {items.map((item) => (
            <li key={item.id} className={styles.item}>
              <Link href={`/console/requests/${item.id}`}>
                <span className={styles.itemCustomer}>{item.customer_name ?? "Customer"}</span>
                <span className={styles.itemSummary}>{item.operator_summary}</span>
                <span className={styles.rule}>{item.rule ? (RULES[item.rule] ?? item.rule) : ""}</span>
                <span className={styles.itemMeta}>
                  <span>Waiting {duration(item.age_seconds)}</span>
                  <span>Expires in {duration(item.expires_in_seconds)}</span>
                </span>
              </Link>
            </li>
          ))}
        </ul>
      )}
    </ConsoleShell>
  );
}
