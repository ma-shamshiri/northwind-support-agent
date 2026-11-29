import Link from "next/link";
import type { HTMLAttributes, ReactNode } from "react";

import { Brand } from "@/components/Brand";
import { DemoBanner } from "@/components/DemoBanner";

import styles from "./Layout.module.css";

/**
 * The one header of every screen: the brand on the left, this screen's actions right.
 * Customer screens pass `demo`, which puts the scripted-demo notice inside the header,
 * so it stays wherever the header stays.
 */
export function TopBar({
  subtitle,
  home,
  demo = false,
  children,
}: {
  demo?: boolean;
  subtitle: string;
  /** Where the brand links to; no link where leaving would lose work. */
  home?: string;
  children?: ReactNode;
}) {
  const brand = <Brand subtitle={subtitle} />;
  return (
    <header className={styles.header}>
      {demo ? <DemoBanner /> : null}
      <div className={styles.bar}>
        {home ? (
          <Link href={home} className={styles.home}>
            {brand}
          </Link>
        ) : (
          brand
        )}
        {children ? <div className={styles.actions}>{children}</div> : null}
      </div>
    </header>
  );
}

export function Card({ className, ...rest }: HTMLAttributes<HTMLElement>) {
  return <section className={className ? `${styles.card} ${className}` : styles.card} {...rest} />;
}
