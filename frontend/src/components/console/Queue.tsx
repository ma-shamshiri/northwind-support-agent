"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { actionName } from "@/components/actionStatus";
import { Button } from "@/components/ui/Button";
import { Alert, EmptyState, Skeleton } from "@/components/ui/Feedback";
import { Icon } from "@/components/ui/Icon";
import { duration, listQueue, type OperatorRequest, RULES } from "@/lib/operator";

import { ConsoleShell } from "./ConsoleShell";
import { money } from "./money";
import styles from "./Queue.module.css";
import { useOperator } from "./useOperator";

// The queue has no push channel; a short poll keeps it current while it is open.
const REFRESH_MS = 10_000;
// A request that will run out within this is picked out.
const SOON_SECONDS = 2 * 60 * 60;

export function Queue() {
  const { session, handle } = useOperator();
  const [items, setItems] = useState<OperatorRequest[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Bumped by "Try again": loads at once instead of at the next poll.
  const [asked, setAsked] = useState(0);
  const retry = useCallback(() => setAsked((n) => n + 1), []);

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
  }, [session, handle, asked]);

  if (!session) {
    return null;
  }
  return (
    <ConsoleShell session={session}>
      <div className={styles.head}>
        <h1 className={styles.title}>Waiting for approval</h1>
        {items?.length ? <span className={styles.count}>{items.length}</span> : null}
      </div>
      <p className={styles.lead}>
        Requests customers have confirmed that policy holds for a colleague. Newest first,
        refreshed every 10 seconds.
      </p>
      {error ? (
        <div className={styles.error}>
          <Alert
            tone="danger"
            role="alert"
            actions={
              <Button size="sm" variant="secondary" onClick={retry}>
                Try again
              </Button>
            }
          >
            {error}
            {items?.length ? " The list below may be out of date." : ""}
          </Alert>
        </div>
      ) : null}
      {items === null ? (
        error ? null : (
          <Skeleton label="Loading the queue" />
        )
      ) : items.length === 0 ? (
        <EmptyState title="Nothing is waiting for a decision.">
          <p>New requests appear here on their own.</p>
        </EmptyState>
      ) : (
        <ul className={styles.queue} aria-label="Approval queue">
          {items.map((item) => (
            <li key={item.id}>
              <Link className={styles.item} href={`/console/requests/${item.id}`}>
                <span className={styles.who}>
                  <span className={styles.customer}>{item.customer_name ?? "Customer"}</span>
                  <span className={styles.summary}>{item.operator_summary}</span>
                </span>
                <span className={styles.action}>
                  <span>{actionName(item.action)}</span>
                  {item.credit_cents !== null ? (
                    <span className={styles.amount}>{money(item.credit_cents)}</span>
                  ) : null}
                </span>
                <span className={styles.rule}>
                  {item.rule ? (RULES[item.rule] ?? item.rule) : ""}
                </span>
                <span className={styles.times}>
                  <span>Waiting {duration(item.age_seconds)}</span>
                  <span className={item.expires_in_seconds < SOON_SECONDS ? styles.soon : ""}>
                    {item.expires_in_seconds < SOON_SECONDS ? <Icon name="clock" /> : null}
                    Expires in {duration(item.expires_in_seconds)}
                  </span>
                </span>
                <Icon name="arrowRight" className={styles.go} />
              </Link>
            </li>
          ))}
        </ul>
      )}
    </ConsoleShell>
  );
}
