"use client";

import { useEffect, useState } from "react";
import type { AIConfig } from "../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../lib/useDashboardApi";

const show = (value: number | null) => (value === null ? "provider default" : String(value));

// The AI settings actually in force for this project, and where each comes from (plan tasks 7.9 and 7.12). Read-only:
// the project's own values are edited in Settings above; provider, model and limits belong to the whole platform and are
// set on the server. No key or price is ever shown.
export default function AiConfigSection({ projectId }: { projectId: string }) {
  const api = useDashboardApi();
  const [config, setConfig] = useState<AIConfig | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<AIConfig>(`/api/projects/${projectId}/ai-config`)
      .then((value) => !cancelled && setConfig(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, projectId]);

  if (problem) return <p role="alert">{problem}</p>;
  if (!config) return <p className="muted">Loading…</p>;
  const rows: [string, string][] = [
    ["Provider and model", `${config.provider}${config.model ? ` / ${config.model}` : ""} (set for the whole platform)`],
    ["Temperature", `${show(config.temperature)} (${config.temperature_source})`],
    ["Top p", `${show(config.top_p)} (${config.top_p_source})`],
    ["Knowledge snippets per question", `${config.knowledge_snippets} (${config.knowledge_snippets_source})`],
    ["Knowledge match cut-off", `${config.knowledge_cutoff} (${config.knowledge_cutoff_source})`],
    ["Longest answer", `${config.max_output_tokens} tokens`],
    ["Memory", `The last ${config.history_messages} messages are remembered`],
  ];
  return (
    <>
      <dl className="details">
        {rows.map(([label, value]) => (
          <div key={label}>
            <dt>{label}</dt>
            <dd>{value}</dd>
          </div>
        ))}
      </dl>
      {config.free_key_notice && (
        <p className="note">A free-tier AI key is in use: the provider may read prompts and answers. Use test data only.</p>
      )}
    </>
  );
}
