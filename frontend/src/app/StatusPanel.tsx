"use client";

import { useEffect, useState } from "react";
import { checkEndpoint, type CheckResult } from "@/lib/api";

type Status = CheckResult | { state: "loading" };

function StatusRow({ label, status }: { label: string; status: Status }) {
  const icon = status.state === "ok" ? "✅" : status.state === "error" ? "❌" : "⏳";
  const text =
    status.state === "loading"
      ? "Checking..."
      : status.state === "ok"
        ? `OK (${status.detail})`
        : `Problem: ${status.detail}`;

  return (
    <li>
      <span aria-hidden="true">{icon}</span> <strong>{label}:</strong> {text}
    </li>
  );
}

export default function StatusPanel() {
  const [backend, setBackend] = useState<Status>({ state: "loading" });
  const [database, setDatabase] = useState<Status>({ state: "loading" });

  useEffect(() => {
    checkEndpoint("/health", (body) => `environment: ${body.environment}`).then(setBackend);
    checkEndpoint("/health/db", (body) => `pgvector ${body.pgvector}`).then(setDatabase);
  }, []);

  return (
    <section aria-live="polite">
      <h2>System status</h2>
      <ul style={{ listStyle: "none", padding: 0 }}>
        <StatusRow label="Backend" status={backend} />
        <StatusRow label="Database" status={database} />
      </ul>
    </section>
  );
}
