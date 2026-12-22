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
  onAdd: (origin: string) => Promise<void>;
  onRemove: (id: number) => Promise<void>;
}) {
  const [value, setValue] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    const origin = value.trim();
    if (!origin) return;
    await onAdd(origin);
    setValue("");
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
                <button className="btn-danger btn-small" onClick={() => void onRemove(origin.id)}>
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
          <button type="submit" className="btn-primary" disabled={!value.trim()}>
            Add website
          </button>
        </form>
      )}
    </>
  );
}
