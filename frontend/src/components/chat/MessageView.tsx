import { type ReactNode, useState } from "react";

import type { ActionRequest, ActionStatus, Citation, ReplyKind } from "@/lib/api";

import styles from "./Chat.module.css";

// Only what is true: a review card means a request is waiting for a colleague, and
// a handoff only records the case (milestone A finding 1).
const REVIEW: Partial<Record<ReplyKind, string>> = {
  approval_pending: "Waiting for a colleague's review",
  handoff: "Recorded for a colleague",
};

/** A request's status in plain words. */
export const STATUS_LABELS: Record<ActionStatus, string> = {
  proposed: "Waiting for your answer",
  confirmed: "Confirmed, in progress",
  pending_approval: "Waiting for a colleague's review",
  approved: "Approved, in progress",
  executed: "Done",
  failed: "Could not be done",
  rejected: "Not approved",
  cancelled: "Withdrawn",
  expired: "Expired",
};

const SETTLED: ReadonlySet<ActionStatus> = new Set(["executed"]);
const ENDED: ReadonlySet<ActionStatus> = new Set(["failed", "rejected", "cancelled", "expired"]);

function clock(iso: string): string {
  return new Date(iso).toLocaleTimeString(undefined, { hour: "numeric", minute: "2-digit" });
}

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
  const tone = SETTLED.has(request.status)
    ? styles.cardDone
    : ENDED.has(request.status)
      ? styles.cardEnded
      : styles.cardWaiting;

  async function press(choice: "confirm" | "decline") {
    setSending(choice);
    try {
      await onAnswer(choice);
    } finally {
      setSending(null);
    }
  }

  return (
    <section className={`${styles.card} ${tone}`} aria-label="Requested action">
      <p className={styles.cardSummary}>{request.summary}</p>
      <p className={styles.cardStatus}>
        <span className={styles.cardDot} aria-hidden="true" />
        {STATUS_LABELS[request.status]}
        {request.status === "proposed" ? ` · until ${clock(request.expires_at)}` : null}
      </p>
      {request.status === "rejected" && request.decision_note ? (
        <p className={styles.cardNote}>Note from our team: {request.decision_note}</p>
      ) : null}
      {answerable && request.status === "proposed" ? (
        <div className={styles.cardActions}>
          <button
            type="button"
            className={styles.confirm}
            disabled={disabled || sending !== null}
            onClick={() => void press("confirm")}
          >
            {sending === "confirm" ? "Confirming…" : "Confirm"}
          </button>
          <button
            type="button"
            className={styles.decline}
            disabled={disabled || sending !== null}
            onClick={() => void press("decline")}
          >
            {sending === "decline" ? "Withdrawing…" : "No, thanks"}
          </button>
        </div>
      ) : null}
    </section>
  );
}

export function Sources({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) {
    return null;
  }
  return (
    <details className={styles.sources}>
      <summary>
        {citations.length === 1 ? "1 source" : `${citations.length} sources`} from the help
        center
      </summary>
      <ul>
        {citations.map((c) => (
          <li key={`${c.document_id}#${c.section_slug}`}>
            {c.excerpt ? (
              <details className={styles.source}>
                <summary>
                  <span className={styles.sourceTitle}>{c.title}</span>
                  <span className={styles.sourceSection}>{c.section}</span>
                </summary>
                <blockquote className={styles.excerpt}>{c.excerpt}</blockquote>
              </details>
            ) : (
              <>
                <span className={styles.sourceTitle}>{c.title}</span>
                <span className={styles.sourceSection}>{c.section}</span>
              </>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function Paragraphs({ text }: { text: string }) {
  // Plain text from the model: paragraphs on blank lines, line breaks kept.
  return text
    .split(/\n{2,}/)
    .map((paragraph, i) => <p key={i}>{paragraph}</p>);
}

export function CustomerMessage({ content }: { content: string }) {
  return (
    <li className={`${styles.row} ${styles.customerRow}`}>
      <div className={`${styles.bubble} ${styles.customer}`}>
        <span className="visually-hidden">You: </span>
        <Paragraphs text={content} />
      </div>
    </li>
  );
}

export function AssistantMessage({
  content,
  kind,
  citations,
  action,
}: {
  content: string;
  kind: ReplyKind | null;
  citations: Citation[];
  action?: ReactNode;
}) {
  const review = kind ? REVIEW[kind] : undefined;
  return (
    <li className={styles.row}>
      <span className={styles.avatar} aria-hidden="true">
        NF
      </span>
      <div
        className={`${styles.bubble} ${styles.assistant} ${review ? styles.review : ""} ${
          kind === "apology" ? styles.apology : ""
        }`}
      >
        <span className="visually-hidden">Assistant: </span>
        {review ? (
          <p className={styles.reviewLabel}>
            <svg viewBox="0 0 20 20" aria-hidden="true" focusable="false">
              <circle cx="10" cy="7" r="3.2" fill="none" stroke="currentColor" strokeWidth="1.8" />
              <path
                d="M3.5 17c.8-3.2 3.4-5 6.5-5s5.7 1.8 6.5 5"
                fill="none"
                stroke="currentColor"
                strokeWidth="1.8"
                strokeLinecap="round"
              />
            </svg>
            {review}
          </p>
        ) : null}
        <Paragraphs text={content} />
        {action}
        <Sources citations={citations} />
      </div>
    </li>
  );
}
