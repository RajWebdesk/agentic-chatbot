"use client";

import { useEffect, useState } from "react";
import type { UsageSummary } from "../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../lib/useDashboardApi";

// Basic usage numbers for the project (plan task 7.11). Read-only; every member may look.
export default function UsageSection({ projectId }: { projectId: string }) {
  const api = useDashboardApi();
  const [days, setDays] = useState(30);
  const [usage, setUsage] = useState<UsageSummary | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    api<UsageSummary>(`/api/projects/${projectId}/usage?days=${days}`)
      .then((value) => {
        if (cancelled) return;
        setUsage(value);
        setProblem(null);
      })
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, projectId, days]);

  return (
    <>
      <label className="switcher">
        Period
        <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
        </select>
      </label>
      {problem && <p role="alert">{problem}</p>}
      {!usage && !problem && <p className="muted">Loading…</p>}
      {usage && (
        <>
          <div className="stats">
            <Stat label="Assistant replies" value={usage.replies.toLocaleString()} note={`in ${usage.conversations} conversations`} />
            <Stat
              label="Average time to answer"
              value={usage.average_latency_ms === null ? "—" : `${(usage.average_latency_ms / 1000).toFixed(1)} s`}
            />
            <Stat
              label="AI tokens"
              value={(usage.input_tokens + usage.output_tokens).toLocaleString()}
              note={`${usage.input_tokens.toLocaleString()} in, ${usage.output_tokens.toLocaleString()} out · ${usage.model_calls} model calls, ${usage.tool_calls} tool calls`}
            />
            <Stat
              label="Estimated cost"
              value={usage.estimated_cost_usd === null ? "—" : `$${usage.estimated_cost_usd.toFixed(4)}`}
              note={usage.estimated_cost_usd === null ? "Model prices are not set on the server" : undefined}
            />
            <Stat
              label="Answer checks"
              value={(usage.guard.ok ?? 0).toLocaleString()}
              note={`fine · ${usage.guard.corrected ?? 0} corrected, ${usage.guard.replaced ?? 0} replaced`}
            />
          </div>
          {usage.per_day.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th>Day</th>
                  <th className="numeric">Replies</th>
                  <th className="numeric">Tokens in</th>
                  <th className="numeric">Tokens out</th>
                </tr>
              </thead>
              <tbody>
                {usage.per_day.map((row) => (
                  <tr key={row.day}>
                    <td>{row.day}</td>
                    <td className="numeric">{row.replies}</td>
                    <td className="numeric">{row.input_tokens.toLocaleString()}</td>
                    <td className="numeric">{row.output_tokens.toLocaleString()}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </>
      )}
    </>
  );
}

function Stat({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <div className="stat">
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}</span>
      {note && <small>{note}</small>}
    </div>
  );
}
