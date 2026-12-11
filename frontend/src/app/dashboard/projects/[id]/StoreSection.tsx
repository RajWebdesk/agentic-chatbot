"use client";

import { useEffect, useState, type FormEvent } from "react";
import type { StoreState } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";

// The project's Shopify store (plan tasks 7.6 and 7.14). The private token is typed here once, sent over the secure
// connection, checked against the store and stored encrypted by the backend. It is never shown again: this page can only
// replace it. Owner and admin may connect or switch it off; everyone in the project may see whether it is connected.
export default function StoreSection({ projectId, editable }: { projectId: string; editable: boolean }) {
  const api = useDashboardApi();
  const url = `/api/projects/${projectId}/store`;
  const [state, setState] = useState<StoreState | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [domain, setDomain] = useState("");
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    let cancelled = false;
    api<StoreState>(url)
      .then((value) => !cancelled && setState(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, url]);

  async function connect(event: FormEvent) {
    event.preventDefault();
    if (busy || !domain.trim() || !token.trim()) return;
    setBusy(true);
    setProblem(null);
    setNotice(null);
    try {
      const saved = await api<StoreState>(url, jsonInit("PUT", { shop_domain: domain, token }), 30_000);
      setState(saved);
      setNotice(`Connected${saved.shop_name ? ` to ${saved.shop_name}` : ""}.`);
      setToken(""); // the token is not kept anywhere on this page
    } catch (error) {
      setProblem((error as Error).message);
    } finally {
      setBusy(false);
    }
  }

  async function disconnect() {
    if (!window.confirm("Switch the store off? The assistant will stop answering from its products until you connect it again.")) return;
    setProblem(null);
    setNotice(null);
    try {
      await api(url, { method: "DELETE" });
      setState(await api<StoreState>(url));
      setNotice("Store switched off.");
    } catch (error) {
      setProblem((error as Error).message);
    }
  }

  if (!state) return problem ? <p role="alert">{problem}</p> : <p>Loading…</p>;
  return (
    <>
      {problem && <p role="alert">{problem}</p>}
      {notice && <p role="status">{notice}</p>}
      <p>
        {state.connected ? (
          <>
            Connected to <strong>{state.shop_domain}</strong> ({state.platform}).
          </>
        ) : state.status === "disabled" ? (
          <>
            Switched off (was <strong>{state.shop_domain}</strong>).
          </>
        ) : (
          "No store connected yet. The assistant cannot look up products until one is."
        )}
      </p>
      {editable && (
        <form onSubmit={connect} style={{ display: "grid", gap: "0.5rem", maxWidth: "36rem" }}>
          <label style={{ display: "grid", gap: "0.25rem" }}>
            <span>Shop address</span>
            <input
              value={domain}
              onChange={(event) => setDomain(event.target.value)}
              placeholder="your-store.myshopify.com"
              maxLength={255}
              autoComplete="off"
            />
          </label>
          <label style={{ display: "grid", gap: "0.25rem" }}>
            <span>Private storefront token (Headless channel)</span>
            <input
              type="password"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              maxLength={512}
              autoComplete="off"
            />
            <small>Never shown again after saving. Use a development store with test data only while the AI key is a free one.</small>
          </label>
          <div>
            <button type="submit" disabled={busy || !domain.trim() || !token.trim()}>
              {busy ? "Checking the store…" : state.connected ? "Replace the connection" : "Connect store"}
            </button>{" "}
            {state.connected && (
              <button type="button" onClick={() => void disconnect()}>
                Switch store off
              </button>
            )}
          </div>
        </form>
      )}
    </>
  );
}
