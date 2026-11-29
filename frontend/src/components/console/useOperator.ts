"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useSyncExternalStore } from "react";

import { ApiError } from "@/lib/api";
import { operatorSnapshot, parseOperator, saveOperator } from "@/lib/operator";

import { problem } from "./problem";

// sessionStorage has no change events within a tab; nothing to subscribe to.
const noSubscription = () => () => undefined;

const LOGIN = "/console/login";
// The sign-in page says why it is being shown.
const LOGIN_ENDED = `${LOGIN}?ended=1`;

/** The signed-in operator, or a redirect to the login page. */
export function useOperator() {
  const router = useRouter();
  // undefined while rendering on the server, where sessionStorage does not exist.
  const raw = useSyncExternalStore(noSubscription, operatorSnapshot, () => undefined);
  const session = useMemo(() => (raw === undefined ? undefined : parseOperator(raw)), [raw]);
  // A session the server ended is cleared before this page is left; remember why.
  const ended = useRef(false);

  useEffect(() => {
    if (session === null) {
      // A stored session that no longer counts has expired.
      router.replace(raw || ended.current ? LOGIN_ENDED : LOGIN);
    }
  }, [session, raw, router]);

  /** For an API error: an expired or wrong session goes back to the login page. */
  const handle = useCallback(
    (error: unknown): string => {
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
        ended.current = error.status === 401;
        saveOperator(null);
        router.replace(ended.current ? LOGIN_ENDED : LOGIN);
        return "Please sign in as an operator.";
      }
      return problem(error);
    },
    [router],
  );

  return { session, handle };
}
