"use client";

import Link from "next/link";
import { useParams } from "next/navigation";
import { useEffect, useState } from "react";
import type { ConversationItem, ConversationPage } from "../../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../../lib/useDashboardApi";
import VisitorLabel from "./VisitorLabel";

// Conversation history for one project, newest first (plan task 7.8). Read-only. These are customers' words:
// do not copy them anywhere they should not go.
export default function ConversationsList() {
  const { id } = useParams<{ id: string }>();
  const api = useDashboardApi();
  const [items, setItems] = useState<ConversationItem[] | null>(null);
  const [next, setNext] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<ConversationPage>(`/api/projects/${id}/conversations`)
      .then((page) => {
        if (cancelled) return;
        setItems(page.conversations);
        setNext(page.next_before);
      })
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, id]);

  async function more() {
    if (!next || loadingMore) return;
    setLoadingMore(true);
    try {
      const page = await api<ConversationPage>(`/api/projects/${id}/conversations?before=${encodeURIComponent(next)}`);
      setItems((current) => [...(current ?? []), ...page.conversations]);
      setNext(page.next_before);
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setLoadingMore(false);
    }
  }

  return (
    <div className="stack">
      <div>
        <p>
          <Link href={`/dashboard/projects/${id}`}>← Back to the project</Link>
        </p>
        <h1>Conversations</h1>
      </div>
      {problem && <p role="alert">{problem}</p>}
      {!items && !problem && <p className="muted">Loading…</p>}
      {items?.length === 0 && <p className="empty">No conversations yet.</p>}
      {items && items.length > 0 && (
        <ul className="rows card-list">
          {items.map((item) => (
            <li key={item.id} className="row">
              <span className="row-text">
                <Link href={`/dashboard/projects/${id}/conversations/${item.id}`}>{item.preview || "(no message)"}</Link>
                <VisitorLabel visitor={item} />
                <small>
                  {new Date(item.updated_at).toLocaleString()} · {item.message_count} messages
                </small>
              </span>
            </li>
          ))}
        </ul>
      )}
      {next && (
        <div>
          <button onClick={() => void more()} disabled={loadingMore}>
            {loadingMore ? "Loading…" : "Older conversations"}
          </button>
        </div>
      )}
    </div>
  );
}
