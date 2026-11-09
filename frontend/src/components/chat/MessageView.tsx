import type { Citation, ReplyKind } from "@/lib/api";

import styles from "./Chat.module.css";

const REVIEW: Partial<Record<ReplyKind, string>> = {
  approval_pending: "A colleague needs to review this",
  handoff: "Passed to a colleague",
};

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
            <span className={styles.sourceTitle}>{c.title}</span>
            <span className={styles.sourceSection}>{c.section}</span>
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
}: {
  content: string;
  kind: ReplyKind | null;
  citations: Citation[];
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
        <Sources citations={citations} />
      </div>
    </li>
  );
}
