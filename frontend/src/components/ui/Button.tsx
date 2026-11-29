import Link from "next/link";
import type { ButtonHTMLAttributes, ComponentProps, Ref } from "react";

import styles from "./Button.module.css";
import { Spinner } from "./Feedback";

export type ButtonVariant = "primary" | "secondary" | "ghost" | "danger" | "dangerOutline";
export type ButtonSize = "sm" | "md" | "lg";

interface Look {
  variant?: ButtonVariant | undefined;
  size?: ButtonSize | undefined;
  block?: boolean | undefined;
}

function classes({ variant = "primary", size = "md", block }: Look, extra?: string): string {
  return [styles.button, styles[variant], styles[size], block ? styles.block : "", extra]
    .filter(Boolean)
    .join(" ");
}

export function Button({
  variant,
  size,
  block,
  loading = false,
  disabled,
  className,
  children,
  type = "button",
  ref,
  ...rest
}: Look &
  ButtonHTMLAttributes<HTMLButtonElement> & { loading?: boolean | undefined; ref?: Ref<HTMLButtonElement> | undefined }) {
  return (
    <button
      ref={ref}
      type={type}
      className={classes({ variant, size, block }, className)}
      disabled={disabled || loading}
      {...rest}
    >
      {loading ? <Spinner /> : null}
      {children}
    </button>
  );
}

export function ButtonLink({
  variant,
  size,
  block,
  className,
  ...rest
}: Look & ComponentProps<typeof Link>) {
  return <Link className={classes({ variant, size, block }, className)} {...rest} />;
}
