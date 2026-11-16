"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { STATUS_LABELS } from "@/components/chat/MessageView";
import type { Message } from "@/lib/api";
import { heardParts } from "@/lib/voice";
import {
  decide,
  duration,
  getRequest,
  type OperatorRequestDetail,
  RULES,
  type TraceEntry,
} from "@/lib/operator";

import styles from "./Console.module.css";
import { ConsoleShell } from "./ConsoleShell";
import { useOperator } from "./useOperator";

const EVENTS: Record<string, string> = {
  proposed: "Proposed by the assistant",
  confirmed: "Confirmed by the customer",
  declined: "Declined by the customer",
  superseded: "Replaced by a newer proposal",
  approval_requested: "Sent for approval",
  approved: "Approved",
  rejected: "Rejected",
  expired: "Expired",
  executed: "Carried out",
  failed: "Refused by the billing system",
};

// What each evidence tool's result shows, for the operator.
const EVIDENCE: Record<string, string> = {
  get_device_status: "Devices and connection history",
  check_outages: "Outages in the area",
  list_invoices: "Invoices",
  list_credits: "Credits",
  list_appointments: "Technician visits",
};

function money(cents: unknown): string {
  return typeof cents === "number" ? `$${(cents / 100).toFixed(2)}` : "-";
}

function time(iso: string): string {
  return new Date(iso).toLocaleString(undefined, {
    month: "short",
    day: "numeric",
    hour: "numeric",
    minute: "2-digit",
    second: "2-digit",
  });
}

function Step({ entry }: { entry: TraceEntry }) {
  if (entry.kind === "customer") {
    return (
      <li className={styles.message}>
        <span className={styles.speaker}>Customer</span>
        {entry.text}
      </li>
    );
  }
  if (entry.kind === "reply" || entry.kind === "assistant") {
    return (
      <li className={styles.message}>
        <span className={styles.speaker}>Reply{entry.name ? ` (${entry.name})` : ""}</span>
        {entry.text}
      </li>
    );
  }
  const call = entry.kind === "tool_call";
  return (
    <li className={`${styles.step} ${call ? styles.stepCall : styles.stepResult}`}>
      <span className={styles.stepHead}>
        {call ? "Tool call: " : "Result: "}
        {entry.name}
        {entry.status ? <span className={styles.status}> · {entry.status}</span> : null}
      </span>
      <pre className={styles.code}>
        {call ? JSON.stringify(entry.arguments, null, 2) : entry.text}
      </pre>
    </li>
  );
}

export function RequestDetail({ id }: { id: string }) {
  const { session, handle } = useOperator();
  const [request, setRequest] = useState<OperatorRequestDetail | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [sending, setSending] = useState<"approve" | "reject" | null>(null);
  const [done, setDone] = useState<string | null>(null);

  const load = useCallback(async () => {
    if (!session) {
      return;
    }
    try {
      setRequest(await getRequest(session.token, id));
    } catch (failure) {
      setError(handle(failure));
    }
  }, [session, id, handle]);

  useEffect(() => {
    if (!session) {
      return;
    }
    let active = true;
    getRequest(session.token, id)
      .then((loaded) => {
        if (active) {
          setRequest(loaded);
        }
      })
      .catch((failure: unknown) => {
        if (active) {
          setError(handle(failure));
        }
      });
    return () => {
      active = false;
    };
  }, [session, id, handle]);

  async function submit(decision: "approve" | "reject") {
    if (!session) {
      return;
    }
    setSending(decision);
    setError(null);
    try {
      await decide(session.token, id, decision, note);
      setDone(
        decision === "approve"
          ? "Approved. It runs now and the customer sees the outcome in their conversation."
          : "Rejected. The customer has been told, with your note.",
      );
      await load();
    } catch (failure) {
      setError(handle(failure));
      await load();
    } finally {
      setSending(null);
    }
  }

  if (!session) {
    return null;
  }
  const policy = request?.policy ?? null;
  const rule = request?.rule ? (RULES[request.rule] ?? request.rule) : null;
  return (
    <ConsoleShell session={session}>
      <Link className={styles.back} href="/console">
        Back to the queue
      </Link>
      {error ? (
        <p className={styles.error} role="alert">
          {error}
        </p>
      ) : null}
      {request ? (
        <>
          <h1 className={styles.title}>{request.operator_summary}</h1>
          <p className={styles.lead}>
            {request.customer_name ? `${request.customer_name} · ` : null}
            {STATUS_LABELS[request.status]}
            {request.status === "pending_approval"
              ? ` · waiting ${duration(request.age_seconds)} · expires in ${duration(request.expires_in_seconds)}`
              : null}
          </p>
          <div className={styles.grid}>
            <div className={styles.stack}>
              {request.status === "pending_approval" ? (
                <section className={`${styles.panel} ${styles.section} ${styles.decision}`}>
                  <h2>Decision</h2>
                  <label htmlFor="note">Note for the customer (optional)</label>
                  <textarea
                    id="note"
                    rows={3}
                    maxLength={500}
                    value={note}
                    onChange={(e) => setNote(e.target.value)}
                  />
                  <div className={styles.actions}>
                    <button
                      type="button"
                      className={styles.approve}
                      disabled={sending !== null}
                      onClick={() => void submit("approve")}
                    >
                      {sending === "approve" ? "Approving…" : "Approve"}
                    </button>
                    <button
                      type="button"
                      className={styles.reject}
                      disabled={sending !== null}
                      onClick={() => void submit("reject")}
                    >
                      {sending === "reject" ? "Rejecting…" : "Reject"}
                    </button>
                  </div>
                </section>
              ) : null}
              {done ? (
                <p className={styles.notice} role="status">
                  {done}
                </p>
              ) : null}
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>Why it needs a colleague</h2>
                <dl className={styles.facts}>
                  <dt>Rule</dt>
                  <dd>{rule ?? "-"}</dd>
                  {request.credit_cents !== null ? (
                    <>
                      <dt>This credit</dt>
                      <dd>{money(request.credit_cents)}</dd>
                      <dt>Issued, last 7 days</dt>
                      <dd>{money(policy?.issued_cents)}</dd>
                      <dt>Waiting elsewhere</dt>
                      <dd>{money(policy?.waiting_cents)}</dd>
                    </>
                  ) : null}
                  <dt>Customer confirmed</dt>
                  <dd>{request.summary}</dd>
                </dl>
              </section>
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>Agent&apos;s note</h2>
                <p>{request.agent_note ?? "No note."}</p>
                <p className={styles.hint}>
                  Written by the model. Check it against the evidence below, which the system
                  recorded from what the agent had read.
                </p>
                <h2>Evidence (system records)</h2>
                {request.evidence.length === 0 ? (
                  <p className={styles.hint}>The agent had read no account records.</p>
                ) : (
                  <ul className={styles.list} aria-label="Evidence">
                    {request.evidence.map((item) => (
                      <li key={item.tool}>
                        <span className={styles.speaker}>{EVIDENCE[item.tool] ?? item.tool}</span>
                        <pre className={styles.code}>{item.result}</pre>
                      </li>
                    ))}
                  </ul>
                )}
              </section>
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>Exact action</h2>
                <pre className={styles.code}>
                  {JSON.stringify({ action: request.action, ...request.arguments }, null, 2)}
                </pre>
                {request.result ? (
                  <>
                    <h2>Billing system answer</h2>
                    <pre className={styles.code}>{JSON.stringify(request.result, null, 2)}</pre>
                  </>
                ) : null}
              </section>
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>Audit log</h2>
                <ol className={`${styles.list} ${styles.timeline}`} aria-label="Audit log">
                  {request.audit.map((event) => (
                    <li key={event.id}>
                      <time dateTime={event.created_at}>{time(event.created_at)}</time>
                      <span>
                        {EVENTS[event.event] ?? event.event}
                        {event.actor ? ` by ${event.actor}` : ` (${event.actor_type})`}
                        {typeof event.details.note === "string" ? `: "${event.details.note}"` : ""}
                      </span>
                    </li>
                  ))}
                </ol>
              </section>
            </div>
            <div className={styles.stack}>
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>Conversation</h2>
                <ol className={styles.list} aria-label="Conversation">
                  {request.messages.map((message) => (
                    <li key={message.id} className={styles.message}>
                      <span className={styles.speaker}>
                        {message.role === "user" ? (request.customer_name ?? "Customer") : "Assistant"}
                        {message.channel === "voice" && (
                          <span className={styles.channel}> by voice</span>
                        )}
                      </span>
                      <MessageText message={message} />
                    </li>
                  ))}
                </ol>
              </section>
              <section className={`${styles.panel} ${styles.section}`}>
                <h2>What the agent did</h2>
                <ol className={styles.list} aria-label="Agent trace">
                  {request.trace.map((entry, i) => (
                    <Step key={i} entry={entry} />
                  ))}
                </ol>
              </section>
            </div>
          </div>
        </>
      ) : null}
    </ConsoleShell>
  );
}

/** A message; for a spoken reply the customer talked over, the unheard rest is marked. */
function MessageText({ message }: { message: Message }) {
  const parts = heardParts(message);
  if (parts === null) {
    return <>{message.content}</>;
  }
  return (
    <>
      {parts.heard}{" "}
      {parts.notHeard && (
        <span className={styles.notHeard}>
          <span className={styles.notHeardLabel}>not heard:</span> {parts.notHeard}
        </span>
      )}
    </>
  );
}
