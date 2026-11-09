/**
 * The operator console's requests and its session.
 *
 * The operator's token is kept in sessionStorage under its own key, apart from a
 * customer session in the same tab, and never in localStorage (ADR 0001). The routes
 * are operator-only on the server: a customer token gets 403 there, whatever this
 * client does.
 */

import { API_URL, type ActionStatus, ApiError, errorFrom, type Message } from "./api";

export interface OperatorRequest {
  id: string;
  thread_id: string;
  action: string;
  /** The customer's wording ("your invoice"), as they confirmed it. */
  summary: string;
  /** For operators: third person, with the customer's name. */
  operator_summary: string;
  customer_name: string | null;
  status: ActionStatus;
  credit_cents: number | null;
  rule: string | null;
  created_at: string;
  updated_at: string;
  expires_at: string;
  age_seconds: number;
  expires_in_seconds: number;
}

export interface TraceEntry {
  kind: "customer" | "tool_call" | "tool_result" | "reply" | "assistant";
  name: string | null;
  arguments: Record<string, unknown> | null;
  status: string | null;
  text: string | null;
}

export interface AuditEvent {
  id: number;
  event: string;
  actor_type: string;
  actor: string | null;
  details: Record<string, unknown>;
  created_at: string;
}

/** A tool result the agent had read when it proposed the request. */
export interface Evidence {
  tool: string;
  result: string;
}

export interface OperatorRequestDetail extends OperatorRequest {
  arguments: Record<string, unknown>;
  /** Written by the model; to be checked against the evidence. */
  agent_note: string | null;
  evidence: Evidence[];
  policy: Record<string, unknown> | null;
  decision_note: string | null;
  decided_by: string | null;
  result: Record<string, unknown> | null;
  messages: Message[];
  trace: TraceEntry[];
  audit: AuditEvent[];
}

export interface OperatorSession {
  token: string;
  email: string;
  expiresAt: string;
}

const KEY = "northwind.operator";

/** The stored session as a string, for useSyncExternalStore (stable between reads). */
export function operatorSnapshot(): string | null {
  try {
    return window.sessionStorage.getItem(KEY);
  } catch {
    return null;
  }
}

export function parseOperator(raw: string | null): OperatorSession | null {
  try {
    const session = raw ? (JSON.parse(raw) as OperatorSession) : null;
    return session && new Date(session.expiresAt) > new Date() ? session : null;
  } catch {
    return null;
  }
}

export function loadOperator(): OperatorSession | null {
  return parseOperator(operatorSnapshot());
}

export function saveOperator(session: OperatorSession | null): void {
  try {
    if (session) {
      window.sessionStorage.setItem(KEY, JSON.stringify(session));
    } else {
      window.sessionStorage.removeItem(KEY);
    }
  } catch {
    // Blocked storage: the console works until a reload.
  }
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw await errorFrom(response);
  }
  return (await response.json()) as T;
}

function auth(token: string, extra: Record<string, string> = {}): HeadersInit {
  return { Authorization: `Bearer ${token}`, ...extra };
}

export async function login(email: string, password: string): Promise<OperatorSession> {
  const body = await json<{ token: string; expires_at: string; user: { email: string | null } }>(
    await fetch(`${API_URL}/v1/sessions/operator`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ email, password }),
    }),
  );
  if (!body.user.email) {
    throw new ApiError(500, "unexpected", "The login response had no operator.");
  }
  return { token: body.token, email: body.user.email, expiresAt: body.expires_at };
}

export async function logout(token: string): Promise<void> {
  await fetch(`${API_URL}/v1/sessions/current`, { method: "DELETE", headers: auth(token) });
}

export async function listQueue(token: string): Promise<OperatorRequest[]> {
  const body = await json<{ items: OperatorRequest[] }>(
    await fetch(`${API_URL}/v1/operator/action-requests`, { headers: auth(token) }),
  );
  return body.items;
}

export async function getRequest(token: string, id: string): Promise<OperatorRequestDetail> {
  return json(await fetch(`${API_URL}/v1/operator/action-requests/${id}`, { headers: auth(token) }));
}

export async function decide(
  token: string,
  id: string,
  decision: "approve" | "reject",
  note: string,
): Promise<OperatorRequest> {
  return json(
    await fetch(`${API_URL}/v1/operator/action-requests/${id}/decision`, {
      method: "POST",
      headers: auth(token, { "Content-Type": "application/json" }),
      body: JSON.stringify({ decision, ...(note.trim() ? { note: note.trim() } : {}) }),
    }),
  );
}

/** "4 min", "2 h 5 min": how long ago, or how long left. */
export function duration(seconds: number): string {
  const minutes = Math.floor(seconds / 60);
  if (minutes < 1) {
    return "under a minute";
  }
  if (minutes < 60) {
    return `${minutes} min`;
  }
  const hours = Math.floor(minutes / 60);
  return minutes % 60 ? `${hours} h ${minutes % 60} min` : `${hours} h`;
}

/** Why a request needs an operator, in words (agent_core.policy rule codes). */
export const RULES: Record<string, string> = {
  credit_above_threshold: "Credit above $10.00",
  combined_credits_above_threshold:
    "With the account's other credits of the last 7 days, above $10.00",
  plan_downgrade: "Move to a cheaper plan",
  policy_check_unavailable: "Credit history could not be checked",
};
