"use client";

import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import { ACCEPTED_TYPES, MAX_FILE_BYTES, type KnowledgeDocument } from "../../../../lib/dashboardApi";
import { useDashboardApi } from "../../../../lib/useDashboardApi";
import styles from "./knowledge.module.css";

type Notice = { kind: "ok" | "error"; text: string };

// Reading, splitting and embedding a big file takes a while, so wait longer than for other calls.
const UPLOAD_TIMEOUT_MS = 120_000;

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

// The project's documents the assistant answers from (plan task 7.7). Everyone in the project may look; only owner and admin
// may add or delete (the backend checks this on every call).
export default function KnowledgeSection({ projectId, editable }: { projectId: string; editable: boolean }) {
  const api = useDashboardApi();
  const base = `/api/projects/${projectId}/knowledge/documents`;
  const [documents, setDocuments] = useState<KnowledgeDocument[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((key) => key + 1), []);

  useEffect(() => {
    let cancelled = false;
    api<{ documents: KnowledgeDocument[] }>(base)
      .then((value) => {
        if (cancelled) return;
        setDocuments(value.documents);
        setLoadError(null);
      })
      .catch((error: Error) => !cancelled && setLoadError(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, base, reloadKey]);

  async function upload(event: FormEvent) {
    event.preventDefault();
    if (!file || uploading) return;
    if (file.size > MAX_FILE_BYTES) {
      setNotice({ kind: "error", text: `That file is too large. The limit is ${MAX_FILE_BYTES / 1_000_000} MB.` });
      return;
    }
    setUploading(true);
    setNotice(null);
    try {
      const saved = await api<KnowledgeDocument>(
        `${base}?filename=${encodeURIComponent(file.name)}`,
        { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file },
        UPLOAD_TIMEOUT_MS,
      );
      setNotice({ kind: "ok", text: `"${saved.title}" was added (${saved.chunk_count} searchable pieces).` });
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      reload();
    } catch (error) {
      setNotice({ kind: "error", text: (error as Error).message });
    } finally {
      setUploading(false);
    }
  }

  async function remove(document: KnowledgeDocument) {
    if (!window.confirm(`Delete "${document.title}"? The assistant will stop using it.`)) return;
    setDeletingId(document.id);
    setNotice(null);
    try {
      await api(`${base}/${document.id}`, { method: "DELETE" });
      setNotice({ kind: "ok", text: `"${document.title}" was deleted.` });
      reload();
    } catch (error) {
      setNotice({ kind: "error", text: (error as Error).message });
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div>
      <p className={styles.notice}>
        Uploaded text is sent to the AI provider to make it searchable: use test documents only until a paid key is in place.
        Supported files: PDF, Word (.docx) and plain text, up to {MAX_FILE_BYTES / 1_000_000} MB. Scanned (image-only) PDFs are
        not supported yet.
      </p>
      {editable && (
        <form className={styles.uploadForm} onSubmit={upload}>
          <label htmlFor="document-file" className={styles.label}>
            Choose a document
          </label>
          <input
            id="document-file"
            ref={fileInput}
            type="file"
            accept={ACCEPTED_TYPES}
            className={styles.fileInput}
            disabled={uploading}
            onChange={(event) => setFile(event.target.files?.[0] ?? null)}
          />
          <button type="submit" className={styles.primaryButton} disabled={!file || uploading}>
            {uploading ? "Adding…" : "Add document"}
          </button>
        </form>
      )}
      <div aria-live="polite" className={styles.liveRegion}>
        {notice && (
          <p className={notice.kind === "ok" ? styles.okBox : styles.errorBox} role={notice.kind === "ok" ? "status" : "alert"}>
            {notice.text}
          </p>
        )}
      </div>
      {loadError && (
        <p className={styles.errorBox} role="alert">
          {loadError}{" "}
          <button type="button" className={styles.secondaryButton} onClick={reload}>
            Try again
          </button>
        </p>
      )}
      {documents === null && !loadError && <p className={styles.hint}>Loading…</p>}
      {documents?.length === 0 && <p className={styles.hint}>No documents yet. Add a policy or FAQ and the assistant will answer from it.</p>}
      {documents && documents.length > 0 && (
        <ul className={styles.list}>
          {documents.map((document) => (
            <li key={document.id} className={styles.item}>
              <div className={styles.itemText}>
                <strong className={styles.itemTitle}>{document.title}</strong>
                <span className={styles.meta}>
                  {document.kind.toUpperCase()} · {formatSize(document.size_bytes)} · {document.chunk_count} pieces ·{" "}
                  {new Date(document.created_at).toLocaleString()}
                  {document.status !== "ready" ? ` · ${document.status}` : ""}
                </span>
              </div>
              {editable && (
                <button
                  type="button"
                  className={styles.secondaryButton}
                  disabled={deletingId === document.id}
                  onClick={() => void remove(document)}
                  aria-label={`Delete ${document.title}`}
                >
                  {deletingId === document.id ? "Deleting…" : "Delete"}
                </button>
              )}
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
