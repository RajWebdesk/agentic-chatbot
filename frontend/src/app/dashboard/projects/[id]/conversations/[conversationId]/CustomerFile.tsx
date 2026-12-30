"use client";

import { useEffect, useState } from "react";
import type { ConversationAttachment } from "../../../../../../lib/dashboardApi";
import { useDashboardFile } from "../../../../../../lib/useDashboardApi";

function size(bytes: number): string {
  return bytes < 1_000_000 ? `${Math.max(1, Math.round(bytes / 1000))} KB` : `${(bytes / 1_000_000).toFixed(1)} MB`;
}

// A file the customer sent in the chat. Pictures can be looked at here; everything can be downloaded.
export default function CustomerFile({ projectId, file }: { projectId: string; file: ConversationAttachment }) {
  const fetchFile = useDashboardFile();
  const [picture, setPicture] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const isPicture = file.content_type.startsWith("image/");

  // The picture lives in the browser's memory: give it back when it is no longer shown.
  useEffect(() => {
    if (!picture) return;
    return () => URL.revokeObjectURL(picture);
  }, [picture]);

  async function open(then: (address: string) => void) {
    setBusy(true);
    setProblem(null);
    try {
      then(URL.createObjectURL(await fetchFile(`/api/projects/${projectId}/attachments/${file.id}`)));
    } catch (error) {
      setProblem(error instanceof Error ? error.message : "The file could not be opened.");
    } finally {
      setBusy(false);
    }
  }

  function download(address: string) {
    const link = document.createElement("a");
    link.href = address;
    link.download = file.filename;
    link.click();
    setTimeout(() => URL.revokeObjectURL(address), 60_000);
  }

  return (
    <div className="customer-file">
      <small>
        {file.filename} · {size(file.size_bytes)}
      </small>
      {isPicture && (
        <button type="button" disabled={busy} onClick={() => (picture ? setPicture(null) : open(setPicture))}>
          {picture ? "Hide picture" : "Show picture"}
        </button>
      )}
      <button type="button" disabled={busy} onClick={() => open(download)}>
        {busy ? "Opening…" : "Download"}
      </button>
      {/* eslint-disable-next-line @next/next/no-img-element -- a private file held in memory, not something to optimise */}
      {picture && <img src={picture} alt={`Sent by the customer: ${file.filename}`} />}
      {problem && <small role="alert">{problem}</small>}
    </div>
  );
}
