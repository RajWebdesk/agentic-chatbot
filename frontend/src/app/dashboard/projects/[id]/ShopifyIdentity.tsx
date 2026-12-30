"use client";

import { useEffect, useState, type FormEvent } from "react";
import { API_URL } from "../../../../lib/api";
import type { IdentityState } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";

// Recognising shoppers who are signed in to the Shopify store (D-106). The app's client secret is typed here once, stored
// encrypted by the backend and never shown again. Nothing is drawn while the server has the feature switched off.
export default function ShopifyIdentity({ projectId, widgetId, editable }: { projectId: string; widgetId: string; editable: boolean }) {
  const api = useDashboardApi();
  const url = `/api/projects/${projectId}/store/identity`;
  const [state, setState] = useState<IdentityState | null>(null);
  const [secret, setSecret] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<IdentityState>(url)
      .then((value) => !cancelled && setState(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, url]);

  async function save(event: FormEvent) {
    event.preventDefault();
    if (busy || !secret.trim()) return;
    setBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      setState(await api<IdentityState>(url, jsonInit("PUT", { secret })));
      setSecret(""); // the secret is not kept anywhere on this page
      setNotice("Saved. It is confirmed once a signed-in customer opens the chat on your store.");
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    if (!window.confirm("Stop recognising signed-in customers? Chats already labelled keep their label.")) return;
    setProblem(null);
    setNotice(null);
    try {
      await api(url, { method: "DELETE" });
      setState(await api<IdentityState>(url));
      setNotice("Switched off.");
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  if (!state?.available) return problem ? <p role="alert">{problem}</p> : null;
  return (
    <section>
      <h3>Signed-in customers</h3>
      <p>Shows you which of your store&apos;s signed-in customers a chat belongs to. It does not unlock orders in the chat.</p>
      {problem && <p role="alert">{problem}</p>}
      {notice && <p role="status">{notice}</p>}
      <p className="status-line">
        <span className={state.last_confirmed_at ? "badge badge-ok" : "badge badge-warn"}>
          {state.last_confirmed_at ? "Working" : state.enabled ? "Not confirmed yet" : "Off"}
        </span>
        {state.last_confirmed_at && <span>Shopify last confirmed it on {new Date(state.last_confirmed_at).toLocaleString()}.</span>}
      </p>
      {editable && (
        <form onSubmit={save} className="form">
          <label className="field">
            <span>App proxy address (put this in your Shopify app, with prefix apps and subpath askbott)</span>
            <input value={`${API_URL}/api/shopify/proxy/${widgetId}`} readOnly onFocus={(event) => event.target.select()} />
          </label>
          <label className="field">
            <span>That app&apos;s client secret</span>
            <input type="password" value={secret} onChange={(event) => setSecret(event.target.value)} maxLength={512} autoComplete="off" />
            <small>Stored encrypted and never shown again. To see names and emails, the Admin token also needs permission to read customers.</small>
          </label>
          <div className="actions">
            <button type="submit" className="btn-primary" disabled={busy || !secret.trim()}>
              {state.enabled ? "Replace the secret" : "Save secret"}
            </button>
            {state.enabled && (
              <button type="button" className="btn-danger" onClick={() => void remove()}>
                Switch off
              </button>
            )}
          </div>
        </form>
      )}
    </section>
  );
}
