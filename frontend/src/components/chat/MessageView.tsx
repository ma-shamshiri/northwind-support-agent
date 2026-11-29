import type { ReactNode } from "react";

import { Icon } from "@/components/ui/Icon";
import type { Citation, ReplyKind } from "@/lib/api";

import { Excerpt } from "./Excerpt";
import styles from "./Message.module.css";

// Only what is true: a review card means a request is waiting for a colleague, and
// a handoff only records the case (milestone A finding 1).
const REVIEW: Partial<Record<ReplyKind, string>> = {
  approval_pending: "Waiting for a colleague's review",
  handoff: "Recorded for a colleague",
};
// Once the request is decided or over, the earlier reply must not still say it waits.
const REVIEWED = "Was sent for a colleague's review";

export function Sources({ citations }: { citations: Citation[] }) {
  if (citations.length === 0) {
    return null;
  }
  return (
    <details className={styles.sources}>
      <summary>
        <Icon name="book" />
        {citations.length === 1 ? "1 source" : `${citations.length} sources`} from the help
        center
      </summary>
      <ul>
        {citations.map((c) => (
          <li key={`${c.document_id}#${c.section_slug}`}>
            {c.excerpt ? (
              <details className={styles.source}>
                <summary>
                  <span className={styles.sourceSection}>{c.section}</span>
                  <span className={styles.sourceTitle}>{c.title}</span>
                </summary>
                <Excerpt text={c.excerpt} section={c.section} />
              </details>
            ) : (
              <div className={styles.sourceBare}>
                <span className={styles.sourceSection}>{c.section}</span>
                <span className={styles.sourceTitle}>{c.title}</span>
              </div>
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

/** "9:41 AM" today, "Nov 28, 9:41 AM" otherwise, in the reader's own format. */
function when(iso: string): string {
  const date = new Date(iso);
  const today = date.toDateString() === new Date().toDateString();
  return date.toLocaleString(undefined, {
    ...(today ? {} : { month: "short", day: "numeric" }),
    hour: "numeric",
    minute: "2-digit",
  });
}

function Time({ at }: { at: string | undefined }) {
  return at ? (
    <time className={styles.time} dateTime={at}>
      {when(at)}
    </time>
  ) : null;
}

export function Avatar() {
  return (
    <span className={styles.avatar} aria-hidden="true">
      NF
    </span>
  );
}

export function CustomerMessage({
  content,
  sentAt,
  unanswered = false,
}: {
  content: string;
  sentAt?: string | undefined;
  /** The message's turn failed: it must not look delivered and answered. */
  unanswered?: boolean | undefined;
}) {
  return (
    <li className={`${styles.row} ${styles.customerRow}`}>
      <div className={`${styles.bubble} ${styles.customer} ${unanswered ? styles.unanswered : ""}`}>
        <span className="visually-hidden">You: </span>
        <Paragraphs text={content} />
      </div>
      {unanswered ? (
        <span className={styles.notAnswered}>Not answered</span>
      ) : (
        <Time at={sentAt} />
      )}
    </li>
  );
}

export function AssistantMessage({
  content,
  kind,
  citations,
  action,
  sentAt,
  reviewOver = false,
}: {
  content: string;
  kind: ReplyKind | null;
  citations: Citation[];
  action?: ReactNode;
  sentAt?: string | undefined;
  /** For a reply about a request that is no longer waiting for a colleague. */
  reviewOver?: boolean | undefined;
}) {
  const over = reviewOver && kind === "approval_pending";
  const review = over ? REVIEWED : kind ? REVIEW[kind] : undefined;
  return (
    <li className={styles.row}>
      <Avatar />
      <div className={styles.column}>
        <div
          className={`${styles.bubble} ${styles.assistant} ${review && !over ? styles.review : ""} ${
            kind === "apology" ? styles.apology : ""
          }`}
        >
          <span className="visually-hidden">Assistant: </span>
          {review ? (
            <p className={over ? styles.reviewedLabel : styles.reviewLabel}>
              <Icon name="person" />
              {review}
            </p>
          ) : null}
          <Paragraphs text={content} />
          {action}
          <Sources citations={citations} />
        </div>
        <Time at={sentAt} />
      </div>
    </li>
  );
}
