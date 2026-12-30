"use client";

import { useEffect, useState, type FormEvent } from "react";
import type { StoreState } from "../../../../lib/dashboardApi";
import { jsonInit, useDashboardApi } from "../../../../lib/useDashboardApi";
import ShopifyIdentity from "./ShopifyIdentity";

type Platform = "shopify" | "bigcommerce" | "magento";

// What to ask for on each platform. Shopify and BigCommerce need nothing but the token; the order and cart abilities use the same
// token, so the merchant must grant the scopes listed in the help text (read-only except carts).
const PLATFORMS: Record<Platform, { name: string; address: string; placeholder: string; token: string; help: string }> = {
  shopify: {
    name: "Shopify",
    address: "Shop address",
    placeholder: "your-store.myshopify.com",
    token: "Private storefront token (Headless channel)",
    help: "Order lookup needs a second, read-only Admin token that is set up separately.",
  },
  bigcommerce: {
    name: "BigCommerce",
    address: "Store hash (the part after /stores/ in the API path)",
    placeholder: "abc123xyz",
    token: "API account access token",
    help: "Give the API account only: Products read-only, Orders read-only, Carts modify, Information and settings read-only.",
  },
  magento: {
    name: "Magento / Adobe Commerce",
    address: "Store host name, reachable over https from the internet",
    placeholder: "shop.example.com",
    token: "Integration access token",
    help: "Host name only (no https://, path, port or IP address). Give the integration only: view Products, Orders and Shipments, and read Store configuration. Carts are not available on Magento.",
  },
};

// The project's store (plan tasks 7.6 and 7.14; Phase 9). The private token is typed here once, sent over the secure
// connection, checked against the store and stored encrypted by the backend. It is never shown again: this page can only
// replace it. Owner and admin may connect or switch it off; everyone in the project may see whether it is connected.
export default function StoreSection({ projectId, widgetId, editable }: { projectId: string; widgetId: string; editable: boolean }) {
  const api = useDashboardApi();
  const url = `/api/projects/${projectId}/store`;
  const [state, setState] = useState<StoreState | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [platform, setPlatform] = useState<Platform>("shopify");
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
      const saved = await api<StoreState>(url, jsonInit("PUT", { platform, shop_domain: domain, token }), 30_000);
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
  const labels = PLATFORMS[platform];
  return (
    <>
      {problem && <p role="alert">{problem}</p>}
      {notice && <p role="status">{notice}</p>}
      <p className="status-line">
        <span className={state.connected ? "badge badge-ok" : "badge badge-warn"}>
          {state.connected ? "Connected" : "Not connected"}
        </span>
        <span>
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
        </span>
      </p>
      {editable && (
        <form onSubmit={connect} className="form">
          <label className="field">
            <span>Store platform</span>
            <select
              value={platform}
              onChange={(event) => {
                setPlatform(event.target.value as Platform);
                setDomain(""); // an address for one platform is never valid for another
                setToken("");
              }}
            >
              {(Object.keys(PLATFORMS) as Platform[]).map((key) => (
                <option key={key} value={key}>
                  {PLATFORMS[key].name}
                </option>
              ))}
            </select>
          </label>
          <label className="field">
            <span>{labels.address}</span>
            <input
              value={domain}
              onChange={(event) => setDomain(event.target.value)}
              placeholder={labels.placeholder}
              maxLength={255}
              autoComplete="off"
            />
          </label>
          <label className="field">
            <span>{labels.token}</span>
            <input
              type="password"
              value={token}
              onChange={(event) => setToken(event.target.value)}
              maxLength={512}
              autoComplete="off"
            />
            <small>
              {labels.help} Never shown again after saving. Use a development store with test data only while the AI key is a free
              one.
            </small>
          </label>
          <div className="actions">
            <button type="submit" className="btn-primary" disabled={busy || !domain.trim() || !token.trim()}>
              {busy ? "Checking the store…" : state.connected ? "Replace the connection" : "Connect store"}
            </button>
            {state.connected && (
              <button type="button" className="btn-danger" onClick={() => void disconnect()}>
                Switch store off
              </button>
            )}
          </div>
        </form>
      )}
      {state.connected && state.platform === "shopify" && (
        <ShopifyIdentity key={state.updated_at} projectId={projectId} widgetId={widgetId} editable={editable} />
      )}
    </>
  );
}
