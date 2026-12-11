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
        <p>No website yet. The chat widget cannot start a conversation until one is added.</p>
      ) : (
        <ul>
          {origins.map((origin) => (
            <li key={origin.id}>
              {origin.origin}{" "}
              {editable && <button onClick={() => void onRemove(origin.id)}>Remove</button>}
            </li>
          ))}
        </ul>
      )}
      {editable && (
        <form onSubmit={submit}>
          <input
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder="https://shop.example.com"
            maxLength={300}
            aria-label="Website address"
          />{" "}
          <button type="submit" disabled={!value.trim()}>
            Add website
          </button>
        </form>
      )}
    </>
  );
}
