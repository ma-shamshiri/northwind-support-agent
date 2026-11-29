import {
  type InputHTMLAttributes,
  type ReactNode,
  type TextareaHTMLAttributes,
  useId,
} from "react";

import styles from "./Field.module.css";

/** A labelled text input. The label is the input's accessible name, the hint its description. */
export function TextField({
  label,
  hint,
  ...input
}: { label: string; hint?: string } & InputHTMLAttributes<HTMLInputElement>) {
  const id = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{label}</label>
      <input id={id} className={styles.control} aria-describedby={hint && `${id}-hint`} {...input} />
      {hint ? (
        <p id={`${id}-hint`} className={styles.hint}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}

export function TextAreaField({
  label,
  hint,
  ...input
}: { label: string; hint?: string } & TextareaHTMLAttributes<HTMLTextAreaElement>) {
  const id = useId();
  return (
    <div className={styles.field}>
      <label htmlFor={id}>{label}</label>
      <textarea
        id={id}
        className={styles.control}
        aria-describedby={hint && `${id}-hint`}
        {...input}
      />
      {hint ? (
        <p id={`${id}-hint`} className={styles.hint}>
          {hint}
        </p>
      ) : null}
    </div>
  );
}

/** One choice of a radio group, as a card that is all clickable. */
export function RadioCard({
  label,
  detail,
  ...input
}: { label: ReactNode; detail?: ReactNode } & InputHTMLAttributes<HTMLInputElement>) {
  return (
    <label className={styles.radio}>
      <input type="radio" {...input} />
      <span className={styles.radioText}>
        <span className={styles.radioLabel}>{label}</span>
        {detail ? <span className={styles.radioDetail}>{detail}</span> : null}
      </span>
    </label>
  );
}
