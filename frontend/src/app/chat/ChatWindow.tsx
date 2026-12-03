"use client";

import Link from "next/link";
import { Fragment, useCallback, useEffect, useRef, useState, type FormEvent, type KeyboardEvent } from "react";
import {
  ChatApiError,
  MAX_MESSAGE_CHARS,
  getHistory,
  sendMessage,
  type ChatMessage,
} from "@/lib/chatApi";
import ProductCards from "./ProductCards";
import RichText from "./RichText";
import styles from "./chat.module.css";

// The browser remembers which conversation to reopen. It is only an id (not a secret);
// the messages themselves live in the database.
const STORAGE_KEY = "chat.conversationId";

// A message the user just wrote that has not been confirmed by the server yet.
type Pending = { text: string; status: "sending" | "failed"; error?: string };

export default function ChatWindow() {
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [conversationId, setConversationId] = useState<string | null>(null);
  const [pending, setPending] = useState<Pending | null>(null);
  const [input, setInput] = useState("");
  const [loadingHistory, setLoadingHistory] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [loadAttempt, setLoadAttempt] = useState(0);
  const endRef = useRef<HTMLDivElement>(null);

  const sending = pending?.status === "sending";

  // Reopen the previous conversation when the page opens (or when "Try again" is pressed).
  useEffect(() => {
    let cancelled = false;

    async function restore() {
      const savedId = window.localStorage.getItem(STORAGE_KEY);
      if (!savedId) {
        setLoadingHistory(false);
        return;
      }
      try {
        const history = await getHistory(savedId);
        if (cancelled) return;
        setMessages(history);
        setConversationId(savedId);
        setLoadError(null);
      } catch (error) {
        if (cancelled) return;
        if (error instanceof ChatApiError && (error.status === 404 || error.status === 422)) {
          window.localStorage.removeItem(STORAGE_KEY); // that conversation no longer exists
        } else {
          setLoadError("We could not load your previous conversation.");
        }
      } finally {
        if (!cancelled) setLoadingHistory(false);
      }
    }

    void restore();
    return () => {
      cancelled = true;
    };
  }, [loadAttempt]);

  // Keep the newest message in view.
  useEffect(() => {
    endRef.current?.scrollIntoView({ block: "end" });
  }, [messages, pending]);

  const send = useCallback(
    async (text: string) => {
      setPending({ text, status: "sending" });
      try {
        const result = await sendMessage(text, conversationId);
        window.localStorage.setItem(STORAGE_KEY, result.conversation_id);
        setConversationId(result.conversation_id);
        setMessages((current) => [...current, result.user_message, result.assistant_message]);
        setPending(null);
      } catch (error) {
        if (error instanceof ChatApiError && error.status === 404) {
          // The saved conversation is gone. Start fresh; Retry sends the message again.
          window.localStorage.removeItem(STORAGE_KEY);
          setConversationId(null);
          setMessages([]);
          setPending({
            text,
            status: "failed",
            error:
              "Your earlier conversation could not be found, so a new one will be started. Press Retry to send your message.",
          });
          return;
        }
        setPending({
          text,
          status: "failed",
          error: error instanceof ChatApiError ? error.message : "Something went wrong. Please try again.",
        });
      }
    },
    [conversationId],
  );

  function submit(event?: FormEvent) {
    event?.preventDefault();
    const text = input.trim();
    if (!text || sending || pending?.status === "failed") return;
    setInput("");
    void send(text);
  }

  function onKeyDown(event: KeyboardEvent<HTMLTextAreaElement>) {
    // Enter sends; Shift+Enter adds a new line. Ignore Enter while composing (IME).
    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      submit();
    }
  }

  function startNewConversation() {
    window.localStorage.removeItem(STORAGE_KEY);
    setConversationId(null);
    setMessages([]);
    setPending(null);
    setLoadError(null);
    setInput("");
  }

  const isEmpty = messages.length === 0 && !pending && !loadingHistory && !loadError;
  const nearLimit = input.length > MAX_MESSAGE_CHARS * 0.8;
  const canSend = input.trim().length > 0 && !sending && pending?.status !== "failed";

  return (
    <div className={styles.chat}>
      <header className={styles.header}>
        <div>
          <h1 className={styles.title}>Assistant</h1>
          <Link href="/" className={styles.link}>
            Back to status page
          </Link>
        </div>
        <button
          type="button"
          className={styles.secondaryButton}
          onClick={startNewConversation}
          disabled={sending}
        >
          New conversation
        </button>
      </header>

      <p className={styles.notice}>
        Early preview: the assistant can look up products, prices and stock. It cannot yet look up
        orders or manage carts.
      </p>

      <div className={styles.messages} role="log" aria-live="polite" aria-label="Conversation">
        {loadingHistory && <p className={styles.hint}>Loading your conversation…</p>}

        {loadError && (
          <div className={styles.errorBox} role="alert">
            <p>{loadError}</p>
            <button
              type="button"
              className={styles.secondaryButton}
              onClick={() => {
                setLoadError(null);
                setLoadingHistory(true);
                setLoadAttempt((n) => n + 1);
              }}
            >
              Try again
            </button>
          </div>
        )}

        {isEmpty && <p className={styles.hint}>Say hello to start a conversation.</p>}

        {messages.map((message) => {
          const kind = message.reply?.kind;
          const caution = kind === "tool_failure" || kind === "notice";
          return (
            <Fragment key={message.id}>
              <div
                className={`${styles.bubble} ${message.role === "user" ? styles.user : styles.assistant} ${caution ? styles.caution : ""}`}
              >
                <span className={styles.srOnly}>{message.role === "user" ? "You: " : "Assistant: "}</span>
                {message.role === "assistant" ? <RichText text={message.content} /> : message.content}
              </div>
              {message.role === "assistant" && message.reply?.products?.length ? (
                <ProductCards products={message.reply.products} />
              ) : null}
            </Fragment>
          );
        })}

        {pending && (
          <div className={`${styles.bubble} ${styles.user} ${pending.status === "failed" ? styles.failed : styles.sending}`}>
            <span className={styles.srOnly}>You: </span>
            {pending.text}
          </div>
        )}

        {sending && (
          <p className={styles.hint} role="status">
            Assistant is typing…
          </p>
        )}

        {pending?.status === "failed" && (
          <div className={styles.errorBox} role="alert">
            <p>{pending.error}</p>
            <div className={styles.errorActions}>
              <button
                type="button"
                className={styles.secondaryButton}
                onClick={() => {
                  // Take the unsent text back into the box so it can be edited.
                  setInput(pending.text);
                  setPending(null);
                }}
              >
                Edit
              </button>
              <button type="button" className={styles.primaryButton} onClick={() => void send(pending.text)}>
                Retry
              </button>
            </div>
          </div>
        )}

        <div ref={endRef} />
      </div>

      <form className={styles.composer} onSubmit={submit}>
        <label htmlFor="chat-input" className={styles.srOnly}>
          Your message
        </label>
        <textarea
          id="chat-input"
          className={styles.input}
          value={input}
          onChange={(event) => setInput(event.target.value)}
          onKeyDown={onKeyDown}
          placeholder="Type your message…"
          rows={2}
          maxLength={MAX_MESSAGE_CHARS}
          disabled={loadingHistory}
        />
        <div className={styles.composerRow}>
          <span className={nearLimit ? styles.counterWarn : styles.counter}>
            {nearLimit ? `${input.length} / ${MAX_MESSAGE_CHARS}` : "Enter to send, Shift+Enter for a new line"}
          </span>
          <button type="submit" className={styles.primaryButton} disabled={!canSend}>
            {sending ? "Sending…" : "Send"}
          </button>
        </div>
      </form>
    </div>
  );
}
