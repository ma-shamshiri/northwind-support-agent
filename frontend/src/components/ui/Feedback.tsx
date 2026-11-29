import type { ReactNode } from "react";

import styles from "./Feedback.module.css";
import { Icon, type IconName } from "./Icon";

export type Tone = "info" | "success" | "warning" | "danger" | "neutral";

const ICONS: Record<Tone, IconName> = {
  info: "info",
  success: "check",
  warning: "person",
  danger: "alert",
  neutral: "info",
};

/** A status in words, with a colour and an icon that only repeat what the words say. */
export function StatusPill({
  tone,
  icon,
  children,
}: {
  tone: Tone;
  icon?: IconName | undefined;
  children: ReactNode;
}) {
  return (
    <span className={`${styles.pill} ${styles[tone]}`}>
      <Icon name={icon ?? ICONS[tone]} />
      {children}
    </span>
  );
}

/**
 * A message about the page itself. `role` is the caller's choice: "alert" for something
 * that went wrong just now, "status" for news, none for what was there on arrival.
 */
export function Alert({
  tone,
  title,
  role,
  actions,
  children,
}: {
  tone: Tone;
  title?: string | undefined;
  role?: "alert" | "status" | undefined;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className={`${styles.alert} ${styles[tone]}`} role={role}>
      <Icon name={ICONS[tone]} className={styles.alertIcon} />
      <div className={styles.alertBody}>
        {title ? <p className={styles.alertTitle}>{title}</p> : null}
        <div>{children}</div>
        {actions ? <div className={styles.alertActions}>{actions}</div> : null}
      </div>
    </div>
  );
}

export function Spinner() {
  return <span className={styles.spinner} aria-hidden="true" />;
}

/** Placeholder rows where the layout is known and the data is on its way. */
export function Skeleton({ rows = 3, label }: { rows?: number; label: string }) {
  return (
    <div className={styles.skeleton} role="status">
      <span className="visually-hidden">{label}</span>
      {Array.from({ length: rows }, (_, i) => (
        <span key={i} className={styles.bone} aria-hidden="true" />
      ))}
    </div>
  );
}

export function EmptyState({ title, children }: { title: string; children?: ReactNode }) {
  return (
    <div className={styles.empty}>
      <p className={styles.emptyTitle}>{title}</p>
      {children}
    </div>
  );
}
