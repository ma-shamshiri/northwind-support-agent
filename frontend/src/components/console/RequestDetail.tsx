"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { actionName, STATUS_LABELS, STATUS_LOOK } from "@/components/actionStatus";
import { Button } from "@/components/ui/Button";
import { Alert, Skeleton, StatusPill } from "@/components/ui/Feedback";
import { TextAreaField } from "@/components/ui/Field";
import { Icon } from "@/components/ui/Icon";
import { Card } from "@/components/ui/Layout";
import type { Message } from "@/lib/api";
import {
  decide,
  duration,
  getRequest,
  type OperatorRequestDetail,
  RULES,
  type TraceEntry,
} from "@/lib/operator";
import { heardParts } from "@/lib/voice";

import { ConsoleShell } from "./ConsoleShell";
import { money } from "./money";
import { Code, Record } from "./Record";
import styles from "./RequestDetail.module.css";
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
        {entry.status ? <span className={styles.stepStatus}> · {entry.status}</span> : null}
      </span>
      <Code label={`${call ? "Arguments of" : "Result of"} ${entry.name}`}>
        {call ? JSON.stringify(entry.arguments, null, 2) : entry.text}
      </Code>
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
  return (
    <ConsoleShell session={session}>
      <Link className={styles.back} href="/console">
        <Icon name="arrowLeft" />
        Back to the queue
      </Link>
      {!request && error ? <h1 className={styles.title}>Request not available</h1> : null}
      {error ? (
        <div className={styles.error}>
          <Alert
            tone="danger"
            role="alert"
            actions={
              request ? null : (
                <Button
                  size="sm"
                  variant="secondary"
                  onClick={() => {
                    setError(null);
                    void load();
                  }}
                >
                  Try again
                </Button>
              )
            }
          >
            {error}
          </Alert>
        </div>
      ) : null}
      {request ? (
        <Detail request={request}>
          <Card className={styles.decision} aria-labelledby="decision">
            <h2 id="decision">Decision</h2>
            {done ? (
              <Alert tone="success" role="status">
                {done}
              </Alert>
            ) : null}
            {request.status === "pending_approval" ? (
              <>
                <TextAreaField
                  label="Note for the customer (optional)"
                  rows={3}
                  maxLength={500}
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                />
                <div className={styles.buttons}>
                  <Button
                    loading={sending === "approve"}
                    disabled={sending !== null}
                    onClick={() => void submit("approve")}
                  >
                    {sending === "approve" ? "Approving…" : "Approve"}
                  </Button>
                  <Button
                    variant="dangerOutline"
                    loading={sending === "reject"}
                    disabled={sending !== null}
                    onClick={() => void submit("reject")}
                  >
                    {sending === "reject" ? "Rejecting…" : "Reject"}
                  </Button>
                </div>
              </>
            ) : (
              <>
                <StatusPill
                  tone={STATUS_LOOK[request.status].tone}
                  icon={STATUS_LOOK[request.status].icon}
                >
                  {STATUS_LABELS[request.status]}
                </StatusPill>
                <p className={styles.hint}>No decision is open for this request.</p>
                {request.decided_by ? <p>Decided by {request.decided_by}</p> : null}
                {request.decision_note ? <p>Note: {request.decision_note}</p> : null}
              </>
            )}
          </Card>
        </Detail>
      ) : error ? null : (
        <Skeleton rows={4} label="Loading the request" />
      )}
    </ConsoleShell>
  );
}

/**
 * The record of one request, in the order an operator checks it: why it is held, what
 * the system recorded, what the model says, then the decision (`children`), which sits
 * beside the evidence on a wide screen.
 */
function Detail({
  request,
  children,
}: {
  request: OperatorRequestDetail;
  children: React.ReactNode;
}) {
  const policy = request.policy;
  const rule = request.rule ? (RULES[request.rule] ?? request.rule) : null;
  return (
    <>
      <header className={styles.summary}>
        <p className={styles.eyebrow}>
          <span>{actionName(request.action)}</span>
          {request.credit_cents !== null ? (
            <span className={styles.amount}>{money(request.credit_cents)}</span>
          ) : null}
        </p>
        <h1 className={styles.title}>{request.operator_summary}</h1>
        <p className={styles.meta}>
          {request.customer_name ? `${request.customer_name} · ` : null}
          {STATUS_LABELS[request.status]}
          {request.status === "pending_approval"
            ? ` · waiting ${duration(request.age_seconds)} · expires in ${duration(request.expires_in_seconds)}`
            : null}
        </p>
      </header>
      <div className={styles.grid}>
        <Card>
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
        </Card>
        <Card className={styles.evidence}>
          <h2>Evidence (system records)</h2>
          <p className={styles.hint}>Recorded by the system from what the agent had read.</p>
          {request.evidence.length === 0 ? (
            <p>The agent had read no account records.</p>
          ) : (
            <ul className={styles.list} aria-label="Evidence">
              {request.evidence.map((item) => (
                <li key={item.tool} className={styles.item}>
                  <h3>{EVIDENCE[item.tool] ?? item.tool}</h3>
                  <Record label={EVIDENCE[item.tool] ?? item.tool} text={item.result} />
                </li>
              ))}
            </ul>
          )}
        </Card>
        <Card className={styles.note}>
          <h2>Agent&apos;s note</h2>
          <p>{request.agent_note ?? "No note."}</p>
          <p className={styles.hint}>Written by the model. Check it against the evidence.</p>
        </Card>
        <div className={styles.side}>{children}</div>
        <Card>
          <h2>Exact action</h2>
          <Code label="Exact action">
            {JSON.stringify({ action: request.action, ...request.arguments }, null, 2)}
          </Code>
          {request.result ? (
            <>
              <h2>Billing system answer</h2>
              <Code label="Billing system answer">
                {JSON.stringify(request.result, null, 2)}
              </Code>
            </>
          ) : null}
        </Card>
        <Card>
          <h2>Audit log</h2>
          <ol className={styles.timeline} aria-label="Audit log">
            {request.audit.map((event) => (
              <li key={event.id}>
                <span>
                  {EVENTS[event.event] ?? event.event}
                  {event.actor ? ` by ${event.actor}` : ` (${event.actor_type})`}
                  {typeof event.details.note === "string" ? `: "${event.details.note}"` : ""}
                </span>
                <time dateTime={event.created_at}>{time(event.created_at)}</time>
              </li>
            ))}
          </ol>
        </Card>
        <Card>
          <details className={styles.fold} open>
            <summary>
              <h2>Conversation</h2>
            </summary>
            <ol className={styles.list} aria-label="Conversation">
              {request.messages.map((message) => (
                <li key={message.id} className={styles.message}>
                  <span className={styles.speaker}>
                    {message.role === "user"
                      ? (request.customer_name ?? "Customer")
                      : "Assistant"}
                    {message.channel === "voice" && <span> by voice</span>}
                  </span>
                  <MessageText message={message} />
                </li>
              ))}
            </ol>
          </details>
        </Card>
        <Card>
          <details className={styles.fold}>
            <summary>
              <h2>What the agent did</h2>
            </summary>
            <ol className={styles.list} aria-label="Agent trace">
              {request.trace.map((entry, i) => (
                <Step key={i} entry={entry} />
              ))}
            </ol>
          </details>
        </Card>
      </div>
    </>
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
