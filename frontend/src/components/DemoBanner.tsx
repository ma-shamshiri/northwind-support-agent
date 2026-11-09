"use client";

import { useEffect, useState } from "react";

import { getConfig } from "@/lib/api";

import styles from "./DemoBanner.module.css";

/** Says plainly when replies come from canned scripts rather than a model. */
export function DemoBanner() {
  const [scripted, setScripted] = useState(false);

  useEffect(() => {
    let active = true;
    getConfig()
      .then((config) => {
        if (active) {
          setScripted(config.scripted_demo);
        }
      })
      .catch(() => {
        // The API is unreachable: the pages show that error themselves.
      });
    return () => {
      active = false;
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
