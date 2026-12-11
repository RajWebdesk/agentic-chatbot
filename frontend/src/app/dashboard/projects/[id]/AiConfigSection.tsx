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
  if (!config) return <p>Loading…</p>;
  return (
    <>
      <ul>
        <li>Provider and model: <strong>{config.provider}</strong>{config.model ? ` / ${config.model}` : ""} (set for the whole platform)</li>
        <li>Temperature: {show(config.temperature)} ({config.temperature_source})</li>
        <li>Top p: {show(config.top_p)} ({config.top_p_source})</li>
        <li>Knowledge snippets per question: {config.knowledge_snippets} ({config.knowledge_snippets_source})</li>
        <li>Knowledge match cut-off: {config.knowledge_cutoff} ({config.knowledge_cutoff_source})</li>
        <li>Longest answer: {config.max_output_tokens} tokens; the last {config.history_messages} messages are remembered</li>
      </ul>
      {config.free_key_notice && (
        <p>
          <small>A free-tier AI key is in use: the provider may read prompts and answers. Use test data only.</small>
        </p>
      )}
    </>
  );
}
