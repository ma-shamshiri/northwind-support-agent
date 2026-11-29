import Link from "next/link";
import type { HTMLAttributes, ReactNode } from "react";

import { Brand } from "@/components/Brand";

import styles from "./Layout.module.css";

/** The one header of every screen: the brand on the left, this screen's actions right. */
export function TopBar({
  subtitle,
  home,
  children,
}: {
  subtitle: string;
  /** Where the brand links to; no link where leaving would lose work. */
  home?: string;
  children?: ReactNode;
}) {
  const brand = <Brand subtitle={subtitle} />;
  return (
    <header className={styles.bar}>
      {home ? (
        <Link href={home} className={styles.home}>
          {brand}
        </Link>
      ) : (
        brand
      )}
      {children ? <div className={styles.actions}>{children}</div> : null}
    </header>
  );
}

export function Card({ className, ...rest }: HTMLAttributes<HTMLElement>) {
  return <section className={className ? `${styles.card} ${className}` : styles.card} {...rest} />;
}
