import { useState } from "react";

import { actionName, STATUS_LABELS, STATUS_LOOK } from "@/components/actionStatus";
import { Button } from "@/components/ui/Button";
import { StatusPill } from "@/components/ui/Feedback";
import type { ActionRequest } from "@/lib/api";

import styles from "./ActionCard.module.css";

function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

/**
 * Something the assistant offered to do and where it stands. The summary is written by
 * the server's code and shown word for word; only the customer's press answers it.
 */
export function ActionCard({
  request,
  answerable,
  disabled,
  onAnswer,
}: {
  request: ActionRequest;
  answerable: boolean;
  disabled: boolean;
  onAnswer: (choice: "confirm" | "decline") => Promise<void>;
}) {
  const [sending, setSending] = useState<"confirm" | "decline" | null>(null);
  const look = STATUS_LOOK[request.status];

  async function press(choice: "confirm" | "decline") {
    setSending(choice);
    try {
      await onAnswer(choice);
    } finally {
      setSending(null);
    }
  }

  return (
    // A group, not a landmark: a conversation can hold several of these.
    <div
      className={`${styles.card} ${styles[look.tone]}`}
      role="group"
      aria-label="Requested action"
      data-request={request.id}
      tabIndex={-1}
    >
      <div className={styles.head}>
        <span className={styles.kind}>{actionName(request.action)}</span>
        {/* Keyed by status, so a change is seen to happen. */}
        <span key={request.status} className={styles.status}>
          <StatusPill tone={look.tone} icon={look.icon}>
            {STATUS_LABELS[request.status]}
          </StatusPill>
        </span>
      </div>
      <p className={styles.summary}>{request.summary}</p>
      {request.status === "rejected" && request.decision_note ? (
        <p className={styles.note}>Note from our team: {request.decision_note}</p>
      ) : null}
      {request.status === "proposed" ? (
        <p className={styles.until}>Open until {clock(request.expires_at)}</p>
      ) : null}
      {answerable && request.status === "proposed" ? (
        <div className={styles.actions}>
          <Button
            loading={sending === "confirm"}
            disabled={disabled || sending !== null}
            onClick={() => void press("confirm")}
          >
            {sending === "confirm" ? "Confirming…" : "Confirm"}
          </Button>
          <Button
            variant="secondary"
            loading={sending === "decline"}
            disabled={disabled || sending !== null}
            onClick={() => void press("decline")}
          >
            {sending === "decline" ? "Withdrawing…" : "No, thanks"}
          </Button>
        </div>
      ) : null}
    </div>
  );
}
