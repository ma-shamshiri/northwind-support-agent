"use client";

import { useRouter } from "next/navigation";
import {
  type FormEvent,
  type KeyboardEvent,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { Brand } from "@/components/Brand";
import { DemoBanner } from "@/components/DemoBanner";
import { endSession, type Message } from "@/lib/api";
import { answerable, busy, type Draft, visibleOutgoing } from "@/lib/chatState";
import { clearAll, parseSession, sessionSnapshot, type StoredSession } from "@/lib/session";

import styles from "./Chat.module.css";
import { ActionCard, AssistantMessage, CustomerMessage, Sources } from "./MessageView";
import { useChat } from "./useChat";
import { VoicePanel } from "./VoicePanel";

const MAX_LENGTH = 8000;

const SUGGESTIONS = [
  "My internet keeps dropping in the evening",
  "Is there an outage in my area?",
  "Why is my bill higher this month?",
  "Can I get a credit for the trouble?",
];

// sessionStorage has no change events within a tab; nothing to subscribe to.
const noSubscription = () => () => undefined;

export function Chat() {
  const router = useRouter();
  // undefined while rendering on the server, where sessionStorage does not exist.
  const raw = useSyncExternalStore(noSubscription, sessionSnapshot, () => undefined);
  const session = useMemo(() => (raw === undefined ? undefined : parseSession(raw)), [raw]);

  useEffect(() => {
    if (session === null) {
      router.replace("/");
    }
  }, [session, router]);

  if (!session) {
    return null;
  }
  return <Conversation session={session} />;
}

function Conversation({ session }: { session: StoredSession }) {
  const router = useRouter();
  const expired = useCallback(() => {
    clearAll();
    router.replace("/?expired=1");
  }, [router]);
  const { state, send, retry, canRetry, answer, dismiss } = useChat(session, expired);
  const outgoing = visibleOutgoing(state);
  const answering = busy(state);
  const open = answerable(state);
  // Each request's card sits on the newest message about it.
  const cardOn = useMemo(() => {
    const last = new Map<string, string>();
    for (const message of state.messages) {
      if (message.action_request_id) {
        last.set(message.action_request_id, message.id);
      }
    }
    return last;
  }, [state.messages]);

  function cardFor(message: Message) {
    const id = message.action_request_id;
    const request = id ? state.requests[id] : undefined;
    if (!id || !request || cardOn.get(id) !== message.id) {
      return null;
    }
    return (
      <ActionCard
        request={request}
        answerable={open === id}
        disabled={answering}
        onAnswer={(choice) => answer(id, choice)}
      />
    );
  }
  const end = useRef<HTMLDivElement>(null);

  // Keep the newest text in view while the reply streams in.
  useEffect(() => {
    end.current?.scrollIntoView({ block: "end" });
  }, [state.messages.length, state.draft?.text, outgoing, state.requests]);

  async function leave() {
    clearAll();
    await endSession(session.token).catch(() => undefined);
    router.replace("/");
  }

  return (
    <div className={styles.page}>
      {/* The banner sticks with the header: the mode must stay visible while the
          conversation scrolls (milestone A finding 4). */}
      <div className={styles.top}>
        <DemoBanner />
        <header className={styles.header}>
          <Brand subtitle="Support" />
          <button className={styles.leave} type="button" onClick={() => void leave()}>
            End chat
          </button>
        </header>
      </div>

      <main className={styles.main}>
        <ol className={styles.transcript} role="log" aria-live="polite" aria-label="Conversation">
          <AssistantMessage
            content="Hi, I'm Northwind Fiber's support assistant. I can look into connection problems, outages, your bill and credits. How can I help?"
            kind={null}
            citations={[]}
          />
          {state.messages.map((message) =>
            message.role === "user" ? (
              <CustomerMessage key={message.id} content={message.content} />
            ) : (
              <AssistantMessage
                key={message.id}
                content={message.content}
                kind={message.kind}
                citations={message.citations ?? []}
                action={cardFor(message)}
              />
            ),
          )}
          {outgoing ? <CustomerMessage content={outgoing.content} /> : null}
        </ol>

        {/* The reply being written: outside the live log, so screen readers hear the
            finished reply once rather than every fragment. */}
        {answering ? <DraftReply draft={state.draft} /> : null}

        <div className={styles.status} role="status">
          {state.connection === "reconnecting" ? (
            <p className={styles.reconnecting}>Connection lost. Reconnecting…</p>
          ) : null}
        </div>

        {state.error ? (
          <div className={styles.error} role="alert">
            <p>{state.error}</p>
            <div className={styles.errorActions}>
              {canRetry ? (
                <button type="button" onClick={retry}>
                  Try again
                </button>
              ) : null}
              <button type="button" onClick={dismiss}>
                Dismiss
              </button>
            </div>
          </div>
        ) : null}

        {state.messages.length === 0 && !outgoing && !answering ? (
          <div className={styles.suggestions} aria-label="Suggestions">
            {SUGGESTIONS.map((text) => (
              <button key={text} type="button" onClick={() => send(text)}>
                {text}
              </button>
            ))}
          </div>
        ) : null}
        <div ref={end} className={styles.end} />
      </main>

      <VoicePanel session={session} />
      <Composer disabled={answering} onSend={send} />
    </div>
  );
}

function DraftReply({ draft }: { draft: Draft | null }) {
  const text = draft?.text ?? "";
  return (
    <div className={styles.row} aria-busy="true">
      <span className={styles.avatar} aria-hidden="true">
        NF
      </span>
      <div className={`${styles.bubble} ${styles.assistant}`}>
        {draft?.activity || !text ? (
          <p className={styles.activity}>
            <span className={styles.pulse} aria-hidden="true" />
            {draft?.activity ?? "Writing a reply"}…
          </p>
        ) : null}
        {text ? (
          <p className={styles.streaming}>
            {text}
            <span className={styles.caret} aria-hidden="true" />
          </p>
        ) : null}
        {draft ? <Sources citations={draft.citations} /> : null}
      </div>
    </div>
  );
}

function Composer({ disabled, onSend }: { disabled: boolean; onSend: (text: string) => void }) {
  const [text, setText] = useState("");

  function submit(event?: FormEvent) {
    event?.preventDefault();
    const content = text.trim();
    if (!content || disabled) {
      return;
    }
    onSend(content);
    setText("");
  }

  function keyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends, Shift+Enter adds a line; not while an input method is composing.
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  return (
    <form className={styles.composer} onSubmit={submit}>
      <label className="visually-hidden" htmlFor="message">
        Your message
      </label>
      <textarea
        id="message"
        className={styles.input}
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={keyDown}
        placeholder={disabled ? "The assistant is answering…" : "Write a message"}
        maxLength={MAX_LENGTH}
        rows={1}
        autoComplete="off"
      />
      <button className={styles.send} type="submit" disabled={disabled || !text.trim()}>
        Send
      </button>
    </form>
  );
}
