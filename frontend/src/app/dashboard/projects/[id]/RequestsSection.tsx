"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import type { ReturnRequestItem, SupportRequestItem } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";

const when = (iso: string) => new Date(iso).toLocaleString();

// What customers asked of the team (Phase 9, D-085): people they asked for, and return requests they confirmed. Every member
// of the project may read and mark these. They hold customers' words and order numbers: nothing here is exported.
export default function RequestsSection({ projectId }: { projectId: string }) {
  const api = useDashboardApi();
  const [support, setSupport] = useState<SupportRequestItem[] | null>(null);
  const [returns, setReturns] = useState<ReturnRequestItem[] | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const base = `/api/projects/${projectId}`;

  const load = useCallback(async () => {
    try {
      const [s, r] = await Promise.all([
        api<{ requests: SupportRequestItem[] }>(`${base}/support-requests?status=open`),
        api<{ requests: ReturnRequestItem[] }>(`${base}/return-requests?status=to_review`),
      ]);
      setSupport(s.requests);
      setReturns(r.requests);
      setProblem(null);
    } catch (error) {
      setProblem((error as Error).message);
    }
  }, [api, base]);

  useEffect(() => {
    // Loaded after mount (a plain effect would update state synchronously on some paths).
    const timer = setTimeout(() => void load(), 0);
    return () => clearTimeout(timer);
  }, [load]);

  async function change(path: string, body: unknown) {
    try {
      await api(`${base}/${path}`, jsonInit("PATCH", body));
      await load();
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  const retry = (
    <button type="button" className="btn-small" onClick={() => void load()}>
      {problem ? "Try again" : "Refresh"}
    </button>
  );
  if (support === null || returns === null)
    return problem ? (
      <>
        <p role="alert">{problem}</p>
        <div className="actions">{retry}</div>
      </>
    ) : (
      <p>Loading…</p>
    );

  return (
    <>
      {problem && <p role="alert">{problem}</p>}
      <div className="actions">{retry}</div>
      <h3>Customers who asked for a person ({support.length} open)</h3>
      {support.length === 0 ? (
        <p className="empty">Nothing waiting.</p>
      ) : (
        <ul className="rows">
          {support.map((item) => (
            <li key={item.id} className="row">
              <span className="row-text">
                <span>{item.reason}</span>
                <small>
                  {when(item.created_at)}
                  {item.conversation_id && (
                    <>
                      {" · "}
                      <Link href={`/dashboard/projects/${projectId}/conversations/${item.conversation_id}`}>Read the chat</Link>
                    </>
                  )}
                </small>
              </span>
              <button type="button" className="btn-small" onClick={() => void change(`support-requests/${item.id}`, { status: "handled" })}>
                Mark handled
              </button>
            </li>
          ))}
        </ul>
      )}
      <h3>Return requests to review ({returns.length})</h3>
      <p>
        <small>The customer confirmed these. Nothing is approved or refunded automatically: decide in your store, then mark it reviewed.</small>
      </p>
      {returns.length === 0 ? (
        <p className="empty">Nothing waiting.</p>
      ) : (
        <ul className="rows">
          {returns.map((item) => (
            <li key={item.id} className="row">
              <span className="row-text">
                <span>
                  Order <strong>{item.order_number}</strong>: {item.reason}
                </span>
                <small>
                  {when(item.created_at)}
                  {item.conversation_id && (
                    <>
                      {" · "}
                      <Link href={`/dashboard/projects/${projectId}/conversations/${item.conversation_id}`}>Read the chat</Link>
                    </>
                  )}
                </small>
              </span>
              <button type="button" className="btn-small" onClick={() => void change(`return-requests/${item.id}`, { reviewed: true })}>
                Mark reviewed
              </button>
            </li>
          ))}
        </ul>
      )}
    </>
  );
}
