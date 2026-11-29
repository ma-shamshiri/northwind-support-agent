import type { ReactNode } from "react";

import styles from "./RequestDetail.module.css";

/**
 * A system record as readable fields. Everything in it is shown, with the field names
 * the system uses (underscores aside); the exact text stays one click away.
 */
export function Record({ label, text }: { label: string; text: string }) {
  let value: unknown;
  try {
    value = JSON.parse(text);
  } catch {
    value = undefined;
  }
  if (value === null || typeof value !== "object") {
    return <Code label={label}>{text}</Code>;
  }
  return (
    <>
      {/* It may scroll, so the keyboard must be able to reach it. */}
      <div className={styles.record} tabIndex={0} role="group" aria-label={label}>
        {shown(value)}
      </div>
      <details className={styles.raw}>
        <summary>Exact record</summary>
        <Code label="Exact record">{text}</Code>
      </details>
    </>
  );
}

/** Preformatted text that may scroll, and so can be reached from the keyboard. */
export function Code({ label, children }: { label: string; children: ReactNode }) {
  return (
    <pre className={styles.code} tabIndex={0} role="group" aria-label={label}>
      {children}
    </pre>
  );
}

function name(key: string): string {
  const words = key.replaceAll("_", " ");
  return words.charAt(0).toUpperCase() + words.slice(1);
}

function empty(value: unknown): boolean {
  return (
    value === null ||
    value === "" ||
    (typeof value === "object" && Object.keys(value as object).length === 0)
  );
}

function shown(value: unknown): ReactNode {
  if (empty(value)) {
    return "none";
  }
  if (Array.isArray(value)) {
    return (
      <ul className={styles.items}>
        {value.map((item, i) => (
          <li key={i}>{shown(item)}</li>
        ))}
      </ul>
    );
  }
  if (typeof value === "object") {
    return (
      <dl className={styles.fields}>
        {Object.entries(value as object).map(([key, field]) => (
          <div key={key} className={nested(field) ? styles.nested : styles.field}>
            <dt>{name(key)}</dt>
            <dd>{shown(field)}</dd>
          </div>
        ))}
      </dl>
    );
  }
  return String(value);
}

function nested(value: unknown): boolean {
  return typeof value === "object" && !empty(value);
}
