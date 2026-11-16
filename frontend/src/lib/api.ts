/**
 * The API's shapes and the requests the customer view makes.
 *
 * Types mirror the backend's response models (services/api schemas.py) and the turn
 * event schema (turn_events.py). Every request sends the bearer token explicitly; no
 * cookies are used (ADR 0001).
 */

export const API_URL = (process.env.NEXT_PUBLIC_API_URL ?? "http://127.0.0.1:8000").replace(
  /\/$/,
  "",
);

export interface Citation {
  document_id: string;
  section_slug: string;
  title: string;
  section: string;
  /** The cited text; empty for replies stored before milestone B. */
  excerpt?: string;
}

export type ReplyKind =
  | "answer"
  | "clarifying_question"
  | "no_information"
  | "action_result"
  | "approval_pending"
  | "handoff"
  | "apology"
  | "confirmation_request";

export interface Message {
  id: string;
  thread_id: string;
  role: "user" | "assistant";
  content: string;
  client_message_id: string | null;
  created_at: string;
  kind: ReplyKind | null;
  citations: Citation[] | null;
  /** The action request this message proposes or reports on. */
  action_request_id?: string | null;
  /** Milestone E: typed or spoken; for spoken replies, what the customer heard. */
  channel?: "text" | "voice";
  spoken_content?: string | null;
  interrupted?: boolean | null;
}

/** A started voice call: the LiveKit room and the browser's token to join it. */
export interface VoiceCall {
  room: string;
  url: string;
  token: string;
  expires_at: string;
}

export type ActionStatus =
  | "proposed"
  | "confirmed"
  | "pending_approval"
  | "approved"
  | "rejected"
  | "cancelled"
  | "expired"
  | "executed"
  | "failed";

/** Something the assistant offered to do, and where it stands (ActionRequestOut). */
export interface ActionRequest {
  id: string;
  thread_id: string;
  action: string;
  summary: string;
  status: ActionStatus;
  expires_at: string;
  created_at: string;
  updated_at: string;
  decision_note: string | null;
}

export interface ClientConfig {
  scripted_demo: boolean;
}

export interface DemoSession {
  token: string;
  expires_at: string;
}

interface Base {
  turn_id: string;
  attempt: number;
}

/** The events of one turn, by type. */
export type TurnEvent =
  | ({ type: "turn.started" } & Base & { thread_id: string; user_message_id: string })
  | ({ type: "tool.activity" } & Base & { label: string })
  | ({ type: "reply.delta" } & Base & { text: string })
  | ({ type: "reply.citations" } & Base & { message_id: string; citations: Citation[] })
  | ({ type: "turn.restarted" } & Base & { reason: string })
  | ({ type: "turn.completed" } & Base & {
        status: "completed" | "failed";
        replies: Message[];
      })
  | ({ type: "error" } & Base & { code: string; message: string });

export type TurnEventType = TurnEvent["type"];

const EVENT_TYPES: ReadonlySet<string> = new Set<TurnEventType>([
  "turn.started",
  "tool.activity",
  "reply.delta",
  "reply.citations",
  "turn.restarted",
  "turn.completed",
  "error",
]);

/** A typed event from an SSE message, or null for a type this client does not know. */
export function toTurnEvent(event: string, data: string): TurnEvent | null {
  if (!EVENT_TYPES.has(event)) {
    return null;
  }
  return { ...(JSON.parse(data) as object), type: event } as TurnEvent;
}

export function isTerminal(event: TurnEvent): boolean {
  return event.type === "turn.completed" || event.type === "error";
}

/** An error response from the API: {"error": {"code", "message", "details"}}. */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly code: string,
    message: string,
    readonly details: Record<string, unknown>[] | null = null,
    readonly retryAfterSeconds: number | null = null,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export async function errorFrom(response: Response): Promise<ApiError> {
  const retryAfter = Number(response.headers.get("Retry-After"));
  let body: { error?: { code?: string; message?: string; details?: unknown } } = {};
  try {
    body = (await response.json()) as typeof body;
  } catch {
    // Not JSON (a proxy's error page, for example).
  }
  return new ApiError(
    response.status,
    body.error?.code ?? "http_error",
    body.error?.message ?? `The request failed (${response.status}).`,
    Array.isArray(body.error?.details) ? (body.error.details as Record<string, unknown>[]) : null,
    Number.isFinite(retryAfter) && retryAfter > 0 ? retryAfter : null,
  );
}

function headers(token: string | null, extra: Record<string, string> = {}): HeadersInit {
  return {
    ...(token ? { Authorization: `Bearer ${token}` } : {}),
    ...extra,
  };
}

async function json<T>(response: Response): Promise<T> {
  if (!response.ok) {
    throw await errorFrom(response);
  }
  return (await response.json()) as T;
}

export async function getConfig(): Promise<ClientConfig> {
  return json(await fetch(`${API_URL}/v1/config`));
}

export async function createDemoSession(scenario: string | null): Promise<DemoSession> {
  return json(
    await fetch(`${API_URL}/v1/sessions/demo`, {
      method: "POST",
      headers: headers(null, { "Content-Type": "application/json" }),
      body: JSON.stringify(scenario ? { scenario } : {}),
    }),
  );
}

export async function createThread(token: string): Promise<{ id: string }> {
  return json(
    await fetch(`${API_URL}/v1/threads`, {
      method: "POST",
      headers: headers(token, { "Content-Type": "application/json" }),
      body: "{}",
    }),
  );
}

export async function listMessages(token: string, threadId: string): Promise<Message[]> {
  const body = await json<{ items: Message[] }>(
    await fetch(`${API_URL}/v1/threads/${threadId}/messages?limit=500`, {
      headers: headers(token),
    }),
  );
  return body.items;
}

export async function endSession(token: string): Promise<void> {
  await fetch(`${API_URL}/v1/sessions/current`, { method: "DELETE", headers: headers(token) });
}

/** Opens a turn's event stream: by sending the message, or by reconnecting to it. */
export function openTurnStream(
  token: string,
  request:
    | { kind: "send"; threadId: string; clientMessageId: string; content: string }
    | { kind: "follow"; threadId: string; turnId: string },
  lastEventId: string | null,
  signal: AbortSignal,
): Promise<Response> {
  const extra: Record<string, string> = { Accept: "text/event-stream" };
  if (lastEventId) {
    extra["Last-Event-ID"] = lastEventId;
  }
  if (request.kind === "send") {
    return fetch(`${API_URL}/v1/threads/${request.threadId}/messages`, {
      method: "POST",
      headers: headers(token, { ...extra, "Content-Type": "application/json" }),
      body: JSON.stringify({
        client_message_id: request.clientMessageId,
        content: request.content,
      }),
      signal,
      cache: "no-store",
    });
  }
  return fetch(`${API_URL}/v1/threads/${request.threadId}/turns/${request.turnId}/events`, {
    headers: headers(token, extra),
    signal,
    cache: "no-store",
  });
}

export async function listActionRequests(
  token: string,
  threadId: string,
): Promise<ActionRequest[]> {
  const body = await json<{ items: ActionRequest[] }>(
    await fetch(`${API_URL}/v1/threads/${threadId}/action-requests`, { headers: headers(token) }),
  );
  return body.items;
}

/** The Confirm or Decline button: answers a proposal with a structured request. */
export async function answerActionRequest(
  token: string,
  threadId: string,
  requestId: string,
  answer: "confirm" | "decline",
): Promise<ActionRequest> {
  return json(
    await fetch(`${API_URL}/v1/threads/${threadId}/action-requests/${requestId}/${answer}`, {
      method: "POST",
      headers: headers(token),
    }),
  );
}

/** The thread's announcements: background turns and messages added by decisions. */
export function openThreadEvents(
  token: string,
  threadId: string,
  lastEventId: string | null,
  signal: AbortSignal,
): Promise<Response> {
  return fetch(`${API_URL}/v1/threads/${threadId}/events`, {
    headers: headers(token, {
      Accept: "text/event-stream",
      ...(lastEventId ? { "Last-Event-ID": lastEventId } : {}),
    }),
    signal,
    cache: "no-store",
  });
}

export async function startVoiceCall(token: string, threadId: string): Promise<VoiceCall> {
  return json(
    await fetch(`${API_URL}/v1/threads/${threadId}/voice-calls`, {
      method: "POST",
      headers: headers(token),
    }),
  );
}
