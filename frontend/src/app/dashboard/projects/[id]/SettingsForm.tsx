"use client";

import { useState, type FormEvent } from "react";
import type { ProjectSettings } from "../../../../lib/dashboardApi";

type Field = {
  key: Exclude<keyof ProjectSettings, "updated_at" | "enable_order_tools" | "enable_cart_tools">;
  label: string;
  hint: string;
  kind: "text" | "email" | "textarea" | "number";
  step?: string;
  // The server's limits (backend/app/project_schemas.py), so a mistake is pointed out beside the field.
  min?: number;
  max?: number;
  maxLength?: number;
};

const FIELDS: Field[] = [
  { key: "business_name", label: "Business name", hint: "Used by the assistant when it talks about your shop.", kind: "text" },
  { key: "chatbot_name", label: "Assistant name", hint: "What the assistant calls itself. Also the title of the chat window.", kind: "text" },
  { key: "greeting", label: "Greeting", hint: "The first message visitors see in the chat window.", kind: "text" },
  { key: "support_email", label: "Support email", hint: "Where customers are sent for help the assistant cannot give.", kind: "email", maxLength: 254 },
  { key: "project_instructions", label: "Store notes", hint: "Extra notes for the assistant (up to 2000 characters). They never override the platform's safety rules.", kind: "textarea" },
  { key: "ai_temperature", label: "Temperature (0 to 2)", hint: "Lower is steadier. Empty uses the platform default.", kind: "number", step: "any", min: 0, max: 2 },
  { key: "ai_top_p", label: "Top p (above 0, up to 1)", hint: "Empty uses the platform default.", kind: "number", step: "any", min: 0.01, max: 1 },
  { key: "knowledge_top_k", label: "Knowledge snippets (1 to 20)", hint: "How many pieces of your documents the assistant may read per question.", kind: "number", step: "1", min: 1, max: 20 },
  { key: "knowledge_similarity_cutoff", label: "Knowledge match cut-off (0 to 1)", hint: "Higher means stricter matching.", kind: "number", step: "any", min: 0, max: 1 },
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
  onSave: (changes: Record<string, string | number | null>) => Promise<unknown>;
}) {
  const [values, setValues] = useState<Record<string, string>>(() =>
    Object.fromEntries(FIELDS.map((field) => [field.key, asText(settings[field.key])])),
  );
  const [saving, setSaving] = useState(false);
  // When the saved settings change (also from the Abilities page), take the new values into the fields nobody is editing.
  const [seen, setSeen] = useState(settings);
  if (seen !== settings) {
    setSeen(settings);
    setValues((current) =>
      Object.fromEntries(
        FIELDS.map((field) => {
          const typed = current[field.key];
          const untouched = typed.trim() === asText(seen[field.key]) || typed.trim() === asText(settings[field.key]);
          return [field.key, untouched ? asText(settings[field.key]) : typed];
        }),
      ),
    );
  }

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
              type={field.kind}
              step={field.step}
              min={field.min}
              max={field.max}
              maxLength={field.maxLength}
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
