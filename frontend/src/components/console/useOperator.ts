"use client";

import { useRouter } from "next/navigation";
import { useCallback, useEffect, useMemo, useSyncExternalStore } from "react";

import { ApiError } from "@/lib/api";
import { operatorSnapshot, parseOperator, saveOperator } from "@/lib/operator";

// sessionStorage has no change events within a tab; nothing to subscribe to.
const noSubscription = () => () => undefined;

/** The signed-in operator, or a redirect to the login page. */
export function useOperator() {
  const router = useRouter();
  // undefined while rendering on the server, where sessionStorage does not exist.
  const raw = useSyncExternalStore(noSubscription, operatorSnapshot, () => undefined);
  const session = useMemo(() => (raw === undefined ? undefined : parseOperator(raw)), [raw]);

  useEffect(() => {
    if (session === null) {
      router.replace("/console/login");
    }
  }, [session, router]);

  /** For an API error: an expired or wrong session goes back to the login page. */
  const handle = useCallback(
    (error: unknown): string => {
      if (error instanceof ApiError && (error.status === 401 || error.status === 403)) {
        saveOperator(null);
        router.replace("/console/login");
        return "Please sign in as an operator.";
      }
      return error instanceof Error ? error.message : "Something went wrong.";
    },
    [router],
  );

  return { session, handle };
}
