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
      <label>
        Period{" "}
        <select value={days} onChange={(event) => setDays(Number(event.target.value))}>
          <option value={7}>Last 7 days</option>
          <option value={30}>Last 30 days</option>
          <option value={90}>Last 90 days</option>
        </select>
      </label>
      {problem && <p role="alert">{problem}</p>}
      {!usage && !problem && <p>Loading…</p>}
      {usage && (
        <>
          <ul>
            <li>Assistant replies: <strong>{usage.replies}</strong> in {usage.conversations} conversations</li>
            <li>AI tokens: {usage.input_tokens.toLocaleString()} in, {usage.output_tokens.toLocaleString()} out ({usage.model_calls} model calls, {usage.tool_calls} tool calls)</li>
            <li>Average time to answer: {usage.average_latency_ms === null ? "—" : `${(usage.average_latency_ms / 1000).toFixed(1)} s`}</li>
            <li>
              Estimated cost:{" "}
              {usage.estimated_cost_usd === null ? "not available (model prices are not set on the server)" : `$${usage.estimated_cost_usd.toFixed(4)}`}
            </li>
            <li>
              Answer checks: {usage.guard.ok ?? 0} fine, {usage.guard.corrected ?? 0} corrected, {usage.guard.replaced ?? 0} replaced
            </li>
          </ul>
          {usage.per_day.length > 0 && (
            <table>
              <thead>
                <tr>
                  <th align="left">Day</th>
                  <th align="right">Replies</th>
                  <th align="right">Tokens in</th>
                  <th align="right">Tokens out</th>
                </tr>
              </thead>
              <tbody>
                {usage.per_day.map((row) => (
                  <tr key={row.day}>
                    <td>{row.day}</td>
                    <td align="right">{row.replies}</td>
                    <td align="right">{row.input_tokens.toLocaleString()}</td>
                    <td align="right">{row.output_tokens.toLocaleString()}</td>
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
