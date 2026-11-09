import styles from "./Brand.module.css";

/** The Northwind Fiber mark: a strand of fiber bending into an N. */
export function Brand({ subtitle }: { subtitle?: string }) {
  return (
    <div className={styles.brand}>
      <svg className={styles.mark} viewBox="0 0 32 32" aria-hidden="true" focusable="false">
        <rect width="32" height="32" rx="8" fill="currentColor" />
        <path
          d="M9 23V9l14 14V9"
          fill="none"
          stroke="#fff"
          strokeWidth="3"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
        <circle cx="23" cy="9" r="2.4" fill="#8fe3cf" />
      </svg>
      <span className={styles.name}>
        Northwind Fiber
        {subtitle ? <span className={styles.subtitle}>{subtitle}</span> : null}
      </span>
    </div>
  );
}
