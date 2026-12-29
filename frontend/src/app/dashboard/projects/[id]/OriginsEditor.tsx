"use client";

import { useState, type FormEvent } from "react";
import type { ProjectOrigin } from "../../../../lib/dashboardApi";

export default function OriginsEditor({
  origins,
  editable,
  onAdd,
  onRemove,
}: {
  origins: ProjectOrigin[];
  editable: boolean;
  onAdd: (origin: string) => Promise<boolean>;
  onRemove: (id: number) => Promise<boolean>;
}) {
  const [value, setValue] = useState("");
  const [busy, setBusy] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const origin = value.trim();
    if (!origin || busy) return;
    setBusy(true);
    if (await onAdd(origin)) setValue("");
    setBusy(false);
  }

  return (
    <>
      {origins.length === 0 ? (
        <p className="empty">No website yet. The chat widget cannot start a conversation until one is added.</p>
      ) : (
        <ul className="rows">
          {origins.map((origin) => (
            <li key={origin.id} className="row">
              <span className="row-text">{origin.origin}</span>
              {editable && (
                <button
                  className="btn-danger btn-small"
                  aria-label={`Remove ${origin.origin}`}
                  onClick={() => {
                    if (window.confirm(`Remove ${origin.origin}? The chat widget stops working there, including chats that are open now.`))
                      void onRemove(origin.id);
                  }}
                >
                  Remove
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
      {editable && (
        <form onSubmit={submit} className="inline-form">
          <input
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="https://shop.example.com"
            maxLength={300}
            aria-label="Website address"
          />
          <button type="submit" className="btn-primary" disabled={busy || !value.trim()}>
            {busy ? "Adding…" : "Add website"}
          </button>
        </form>
      )}
    </>
  );
}
