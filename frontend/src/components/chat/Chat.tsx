"use client";

import { useRouter } from "next/navigation";
import {
  type FormEvent,
  type KeyboardEvent,
  type Ref,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  useSyncExternalStore,
} from "react";

import { Button } from "@/components/ui/Button";
import { Alert } from "@/components/ui/Feedback";
import { Icon } from "@/components/ui/Icon";
import { TopBar } from "@/components/ui/Layout";
import { endSession, type Message } from "@/lib/api";
import { answerable, busy, type Draft, visibleOutgoing } from "@/lib/chatState";
import { clearAll, parseSession, sessionSnapshot, type StoredSession } from "@/lib/session";

import { ActionCard } from "./ActionCard";
import styles from "./Chat.module.css";
import reply from "./Message.module.css";
import { AssistantMessage, Avatar, CustomerMessage, Sources } from "./MessageView";
import { useChat } from "./useChat";
import { VoicePanel } from "./VoicePanel";

const MAX_LENGTH = 8000;
// How close to the bottom still counts as reading the newest message.
const NEAR_BOTTOM_PX = 96;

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
      // A stored session that no longer counts has expired; say so on arrival.
      router.replace(raw ? "/?expired=1" : "/");
    }
  }, [session, raw, router]);

  if (!session) {
    return null;
  }
  return <Conversation session={session} />;
}

/** Keeps the newest text in view, unless the reader has scrolled up to something older. */
function useFollow(changes: unknown[]) {
  const scroller = useRef<HTMLDivElement>(null);
  const end = useRef<HTMLDivElement>(null);
  const following = useRef(true);
  const [away, setAway] = useState(false);

  const jump = useCallback(() => {
    following.current = true;
    setAway(false);
    end.current?.scrollIntoView({ block: "end" });
  }, []);

  const onScroll = useCallback(() => {
    const box = scroller.current;
    if (box) {
      following.current = box.scrollHeight - box.scrollTop - box.clientHeight < NEAR_BOTTOM_PX;
      setAway(!following.current);
    }
  }, []);

  useEffect(() => {
    if (following.current) {
      end.current?.scrollIntoView({ block: "end" });
    }
    // The caller says what makes the transcript grow.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, changes);

  // The dock grows when a call starts, which shrinks the transcript above it.
  useEffect(() => {
    const box = scroller.current;
    if (!box || typeof ResizeObserver === "undefined") {
      return;
    }
    const observer = new ResizeObserver(() => {
      if (following.current) {
        end.current?.scrollIntoView({ block: "end" });
      }
    });
    observer.observe(box);
    return () => observer.disconnect();
  }, []);

  return { scroller, end, away, jump, onScroll };
}

function Conversation({ session }: { session: StoredSession }) {
  const router = useRouter();
  const expired = useCallback(() => {
    clearAll();
    router.replace("/?expired=1");
  }, [router]);
  const { state, send, retry, reconnectNow, canRetry, answer, dismiss } = useChat(
    session,
    expired,
  );
  const outgoing = visibleOutgoing(state);
  const answering = busy(state);
  const open = answerable(state);
  const reconnecting = state.connection === "reconnecting";
  const composer = useRef<HTMLTextAreaElement>(null);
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
        onAnswer={async (choice) => {
          await answer(id, choice);
          // The pressed button is gone and the card may have moved to a newer message;
          // without this, a keyboard or screen reader user would lose their place.
          setTimeout(() => {
            const cards = document.querySelectorAll<HTMLElement>("[data-request]");
            [...cards]
              .find((card) => card.dataset.request === id)
              ?.focus({ preventScroll: true });
          });
        }}
      />
    );
  }

  const { scroller, end, away, jump, onScroll } = useFollow([
    state.messages.length,
    state.draft?.text,
    outgoing,
    state.requests,
    state.error,
  ]);

  // A reply that sent a request for review, once that request has moved on.
  function reviewOver(message: Message): boolean {
    const request = message.action_request_id
      ? state.requests[message.action_request_id]
      : undefined;
    return request !== undefined && request.status !== "pending_approval";
  }

  // Arriving from another page leaves focus nowhere. With a keyboard, start in the
  // message box; on a touch screen that would open the keyboard over the greeting, so
  // start at the top of the page instead.
  const title = useRef<HTMLHeadingElement>(null);
  // "Start and talk" on the landing page; the voice panel takes focus then.
  const invited = useSyncExternalStore(
    noSubscription,
    () => new URLSearchParams(window.location.search).has("talk"),
    () => false,
  );
  useEffect(() => {
    if (new URLSearchParams(window.location.search).has("talk")) {
      return;
    }
    const touch = window.matchMedia?.("(pointer: coarse)").matches;
    (touch ? title.current : composer.current)?.focus();
  }, []);

  function submit(content: string) {
    jump();
    send(content);
  }

  async function leave() {
    clearAll();
    await endSession(session.token).catch(() => undefined);
    router.replace("/");
  }

  return (
    <div className={styles.page}>
      {/* The banner stays with the header: the mode must stay visible while the
          conversation scrolls (milestone A finding 4). */}
      <div className={styles.top}>
        <TopBar subtitle="Support" demo>
          <Button variant="secondary" size="sm" onClick={() => void leave()}>
            End chat
          </Button>
        </TopBar>
      </div>

      <main className={styles.main}>
        <h1 className="visually-hidden" tabIndex={-1} ref={title}>
          Support chat
        </h1>
        <div className={styles.scroll} ref={scroller} onScroll={onScroll}>
          <div className={styles.thread}>
            <div role="log" aria-live="polite" aria-label="Conversation">
              <ol className={styles.transcript}>
                <AssistantMessage
                  content="Hi, I'm Northwind Fiber's support assistant. I can look into connection problems, outages, your bill and credits. How can I help?"
                  kind={null}
                  citations={[]}
                />
                {state.messages.map((message) =>
                  message.role === "user" ? (
                    <CustomerMessage
                      key={message.id}
                      content={message.content}
                      sentAt={message.created_at}
                    />
                  ) : (
                    <AssistantMessage
                      key={message.id}
                      content={message.content}
                      kind={message.kind}
                      citations={message.citations ?? []}
                      sentAt={message.created_at}
                      action={cardFor(message)}
                      reviewOver={reviewOver(message)}
                    />
                  ),
                )}
                {/* Still here with nothing in flight means its turn failed, also after
                    the error is dismissed. */}
                {outgoing ? (
                  <CustomerMessage content={outgoing.content} unanswered={!answering} />
                ) : null}
              </ol>
            </div>

            {/* The reply being written: outside the live log, so screen readers hear the
                finished reply once rather than every fragment. */}
            {answering ? <DraftReply draft={state.draft} reconnecting={reconnecting} /> : null}

            {state.error ? (
              <Alert
                tone="danger"
                role="alert"
                actions={
                  <>
                    {canRetry ? (
                      <Button size="sm" onClick={retry}>
                        Try again
                      </Button>
                    ) : null}
                    <Button size="sm" variant="secondary" onClick={dismiss}>
                      Dismiss
                    </Button>
                  </>
                }
              >
                {state.error}
              </Alert>
            ) : null}

            {state.messages.length === 0 && !outgoing && !answering ? (
              <div className={styles.suggestions} role="group" aria-label="Suggestions">
                {SUGGESTIONS.map((text) => (
                  <button key={text} type="button" onClick={() => submit(text)}>
                    {text}
                  </button>
                ))}
              </div>
            ) : null}
            <div ref={end} />
          </div>
        </div>

        <div className={styles.dock}>
          {away ? (
            <button type="button" className={styles.jump} onClick={jump}>
              <Icon name="arrowDown" />
              Jump to latest
            </button>
          ) : null}
          <div className={styles.thread}>
            <div role="status">
              {reconnecting ? (
                <div className={styles.reconnecting}>
                  <span>Connection lost. Reconnecting…</span>
                  <Button size="sm" variant="secondary" onClick={reconnectNow}>
                    Retry now
                  </Button>
                </div>
              ) : null}
            </div>
            <VoicePanel session={session} invite={invited} />
            <Composer ref={composer} disabled={answering} onSend={submit} />
          </div>
        </div>
      </main>
    </div>
  );
}

function DraftReply({ draft, reconnecting }: { draft: Draft | null; reconnecting: boolean }) {
  const text = draft?.text ?? "";
  // With the connection lost nothing is being written that we know of; the status
  // above the message box says what is happening.
  if (reconnecting && !text) {
    return null;
  }
  return (
    <div className={reply.row} aria-busy="true">
      <Avatar />
      <div className={reply.column}>
        <div className={`${reply.bubble} ${reply.assistant}`}>
          {!reconnecting && (draft?.activity || !text) ? (
            <p className={reply.activity}>
              <span className={reply.dots} aria-hidden="true">
                <i />
                <i />
                <i />
              </span>
              {draft?.activity ?? "Writing a reply"}…
            </p>
          ) : null}
          {text ? (
            <p>
              {text}
              <span className={reply.caret} aria-hidden="true" />
            </p>
          ) : null}
          {draft ? <Sources citations={draft.citations} /> : null}
        </div>
      </div>
    </div>
  );
}

function Composer({
  ref,
  disabled,
  onSend,
}: {
  ref: Ref<HTMLTextAreaElement>;
  disabled: boolean;
  onSend: (text: string) => void;
}) {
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
        ref={ref}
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
      <Button type="submit" disabled={disabled || !text.trim()} className={styles.send}>
        <Icon name="send" />
        Send
      </Button>
    </form>
  );
}
