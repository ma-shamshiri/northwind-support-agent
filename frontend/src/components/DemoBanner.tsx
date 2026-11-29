"use client";

import { useEffect, useState } from "react";

import { getConfig } from "@/lib/api";

import styles from "./DemoBanner.module.css";

const RETRY_MS = [2000, 4000, 8000, 16000] as const;
const LAST_RETRY_MS = 30_000;

/**
 * Says plainly when replies come from canned scripts rather than a model. It keeps
 * asking until the API answers: a page that once failed to reach the API must not go
 * on without the notice.
 */
export function DemoBanner() {
  const [scripted, setScripted] = useState(false);

  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = (attempt: number) => {
      getConfig()
        .then((config) => {
          if (active) {
            setScripted(config.scripted_demo);
          }
        })
        .catch(() => {
          // The pages show the unreachable API themselves; this only tries again.
          if (active) {
            timer = setTimeout(() => ask(attempt + 1), RETRY_MS[attempt] ?? LAST_RETRY_MS);
          }
        });
    };
    ask(0);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, []);

  if (!scripted) {
    return null;
  }
  return (
    <p className={styles.banner} role="note">
      <strong>Scripted demo mode:</strong> replies are canned, not written by a language model.
    </p>
  );
}
