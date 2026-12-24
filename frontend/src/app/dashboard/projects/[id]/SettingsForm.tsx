"use client";

import { useState, type FormEvent } from "react";
import type { ProjectSettings } from "../../../../lib/dashboardApi";

type Field = {
  key: Exclude<keyof ProjectSettings, "updated_at" | "enable_order_tools" | "enable_cart_tools">;
  label: string;
  hint: string;
  kind: "text" | "textarea" | "number";
  step?: string;
};

const FIELDS: Field[] = [
  { key: "business_name", label: "Business name", hint: "Used by the assistant when it talks about your shop.", kind: "text" },
  { key: "chatbot_name", label: "Assistant name", hint: "What the assistant calls itself. Also the title of the chat window.", kind: "text" },
  { key: "greeting", label: "Greeting", hint: "The first message visitors see in the chat window.", kind: "text" },
  { key: "support_email", label: "Support email", hint: "Where customers are sent for help the assistant cannot give.", kind: "text" },
  { key: "project_instructions", label: "Store notes", hint: "Extra notes for the assistant (up to 2000 characters). They never override the platform's safety rules.", kind: "textarea" },
  { key: "ai_temperature", label: "Temperature (0 to 2)", hint: "Lower is steadier. Empty uses the platform default.", kind: "number", step: "0.1" },
  { key: "ai_top_p", label: "Top p (above 0, up to 1)", hint: "Empty uses the platform default.", kind: "number", step: "0.05" },
  { key: "knowledge_top_k", label: "Knowledge snippets (1 to 20)", hint: "How many pieces of your documents the assistant may read per question.", kind: "number", step: "1" },
  { key: "knowledge_similarity_cutoff", label: "Knowledge match cut-off (0 to 1)", hint: "Higher means stricter matching.", kind: "number", step: "0.05" },
];

const asText = (value: string | number | null) => (value === null ? "" : String(value));

// Only the fields that changed are sent; an emptied field is sent as null, which means "use the platform default".
export default function SettingsForm({
  settings,
  editable,
  onSave,
}: {
  settings: ProjectSettings;
  editable: boolean;
  onSave: (changes: Record<string, string | number | null>) => Promise<void>;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map((field) => [field.key, asText(settings[field.key])])),
  );
  const [saving, setSaving] = useState(false);

  async function submit(event: FormEvent) {
    event.preventDefault();
    const changes: Record<string, string | number | null> = {};
    for (const field of FIELDS) {
      const text = values[field.key].trim();
      if (text === asText(settings[field.key])) continue;
      changes[field.key] = text === "" ? null : field.kind === "number" ? Number(text) : text;
    }
    if (Object.keys(changes).length === 0) return;
    setSaving(true);
    await onSave(changes);
    setSaving(false);
  }

  return (
    <form onSubmit={submit} className="form-grid">
      {FIELDS.map((field) => (
        <label key={field.key} className={field.kind === "textarea" ? "field field-wide" : "field"}>
          <span>{field.label}</span>
          {field.kind === "textarea" ? (
            <textarea
              value={values[field.key]}
              disabled={!editable}
              rows={4}
              maxLength={2000}
              onChange={(event) => setValues({ ...values, [field.key]: event.target.value })}
            />
          ) : (
            <input
              type={field.kind === "number" ? "number" : "text"}
              step={field.step}
              value={values[field.key]}
              disabled={!editable}
              onChange={(event) => setValues({ ...values, [field.key]: event.target.value })}
            />
          )}
          <small>{field.hint}</small>
        </label>
      ))}
      {editable && (
        <div className="actions actions-end field-wide">
          <button type="submit" className="btn-primary" disabled={saving}>
            {saving ? "Saving…" : "Save settings"}
          </button>
        </div>
      )}
    </form>
  );
}
