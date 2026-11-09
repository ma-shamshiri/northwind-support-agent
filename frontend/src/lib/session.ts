/**
 * What the browser keeps between page loads, in sessionStorage only.
 *
 * sessionStorage, never localStorage (ADR 0001): it lives as long as the tab, is not
 * shared with other tabs, and is gone when the tab closes, which limits what a script
 * injected into the page could take. The API token expires after two hours anyway.
 *
 * The message being sent is kept until its turn completes. After a reload, the chat
 * sends it again with the same client_message_id: the API recognises the ID, never
 * stores the message twice and never runs the agent twice; it returns the turn's
 * events instead.
 */

export interface StoredSession {
  token: string;
  threadId: string;
  expiresAt: string;
}

export interface PendingMessage {
  threadId: string;
  clientMessageId: string;
  content: string;
}

const SESSION = "northwind.session";
const PENDING = "northwind.pending";

function storage(): Storage | null {
  try {
    return typeof window === "undefined" ? null : window.sessionStorage;
  } catch {
    // Blocked storage (some privacy settings): the chat works until a reload.
    return null;
  }
}

function read<T>(key: string): T | null {
  try {
    const value = storage()?.getItem(key);
    return value ? (JSON.parse(value) as T) : null;
  } catch {
    return null;
  }
}

function write(key: string, value: unknown): void {
  try {
    if (value === null) {
      storage()?.removeItem(key);
    } else {
      storage()?.setItem(key, JSON.stringify(value));
    }
  } catch {
    // Full or blocked storage: nothing to do.
  }
}

export function loadSession(): StoredSession | null {
  return parseSession(sessionSnapshot());
}

/** The stored session as raw text, for React's useSyncExternalStore: a string, so
 * the same value compares equal between renders. */
export function sessionSnapshot(): string | null {
  try {
    return storage()?.getItem(SESSION) ?? null;
  } catch {
    return null;
  }
}

export function parseSession(raw: string | null): StoredSession | null {
  if (!raw) {
    return null;
  }
  try {
    const session = JSON.parse(raw) as StoredSession;
    return Date.parse(session.expiresAt) > Date.now() ? session : null;
  } catch {
    return null;
  }
}

export function saveSession(session: StoredSession): void {
  write(SESSION, session);
}

export function loadPending(threadId: string): PendingMessage | null {
  const pending = read<PendingMessage>(PENDING);
  return pending?.threadId === threadId ? pending : null;
}

export function savePending(pending: PendingMessage | null): void {
  write(PENDING, pending);
}

export function clearAll(): void {
  write(SESSION, null);
  write(PENDING, null);
}
