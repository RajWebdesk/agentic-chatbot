"use client";

import Link from "next/link";
import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  ACCEPTED_TYPES,
  KnowledgeApiError,
  MAX_FILE_BYTES,
  deleteDocument,
  listDocuments,
  uploadDocument,
  type KnowledgeDocument,
} from "@/lib/knowledgeApi";
import styles from "./knowledge.module.css";

type Notice = { kind: "ok" | "error"; text: string };

function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

function formatDate(iso: string): string {
  const date = new Date(iso);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString();
}

function messageOf(error: unknown): string {
  return error instanceof KnowledgeApiError ? error.message : "Something went wrong. Please try again.";
}

export default function KnowledgePanel() {
  const [documents, setDocuments] = useState<KnowledgeDocument[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [file, setFile] = useState<File | null>(null);
  const [uploading, setUploading] = useState(false);
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  // Bumping this number reloads the list (after an upload, a delete, or "Try again").
  const [reloadKey, setReloadKey] = useState(0);
  const reload = useCallback(() => setReloadKey((key) => key + 1), []);

  useEffect(() => {
    let cancelled = false;

    async function load() {
      try {
        const loaded = await listDocuments();
        if (cancelled) return;
        setDocuments(loaded);
        setLoadError(null);
      } catch (error) {
        if (!cancelled) setLoadError(messageOf(error));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }

    void load();
    return () => {
      cancelled = true;
    };
  }, [reloadKey]);

  async function handleUpload(event: FormEvent) {
    event.preventDefault();
    if (!file || uploading) return;
    if (file.size > MAX_FILE_BYTES) {
      setNotice({ kind: "error", text: `That file is too large. The limit is ${MAX_FILE_BYTES / 1_000_000} MB.` });
      return;
    }
    setUploading(true);
    setNotice(null);
    try {
      const saved = await uploadDocument(file);
      setNotice({ kind: "ok", text: `"${saved.title}" was added (${saved.chunk_count} searchable pieces).` });
      setFile(null);
      if (fileInput.current) fileInput.current.value = "";
      reload();
    } catch (error) {
      setNotice({ kind: "error", text: messageOf(error) });
    } finally {
      setUploading(false);
    }
  }

  async function handleDelete(document: KnowledgeDocument) {
    if (!window.confirm(`Delete "${document.title}"? The assistant will stop using it.`)) return;
    setDeletingId(document.id);
    setNotice(null);
    try {
      await deleteDocument(document.id);
      setNotice({ kind: "ok", text: `"${document.title}" was deleted.` });
      reload();
    } catch (error) {
      setNotice({ kind: "error", text: messageOf(error) });
    } finally {
      setDeletingId(null);
    }
  }

  return (
    <div className={styles.page}>
      <header className={styles.header}>
        <h1 className={styles.title}>Knowledge base</h1>
        <Link href="/" className={styles.link}>
          Back to status page
        </Link>
      </header>

      <p className={styles.notice}>
        Development only: there is no login yet, and uploaded text is sent to the AI provider to make it
        searchable. Use test documents only. Supported files: PDF, Word (.docx) and plain text, up to{" "}
        {MAX_FILE_BYTES / 1_000_000} MB. Scanned (image-only) PDFs are not supported yet.
      </p>

      <form className={styles.uploadForm} onSubmit={handleUpload}>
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

      <div aria-live="polite" className={styles.liveRegion}>
        {notice && (
          <p className={notice.kind === "ok" ? styles.okBox : styles.errorBox} role={notice.kind === "ok" ? "status" : "alert"}>
            {notice.text}
          </p>
        )}
      </div>

      <h2 className={styles.subtitle}>Your documents</h2>
      {loading && <p className={styles.hint}>Loading…</p>}
      {loadError && (
        <p className={styles.errorBox} role="alert">
          {loadError}{" "}
          <button type="button" className={styles.secondaryButton} onClick={reload}>
            Try again
          </button>
        </p>
      )}
      {!loading && !loadError && documents.length === 0 && (
        <p className={styles.hint}>No documents yet. Add a policy or FAQ above and the assistant will answer from it.</p>
      )}
      {documents.length > 0 && (
        <ul className={styles.list}>
          {documents.map((document) => (
            <li key={document.id} className={styles.item}>
              <div className={styles.itemText}>
                <strong className={styles.itemTitle}>{document.title}</strong>
                <span className={styles.meta}>
                  {document.kind.toUpperCase()} · {formatSize(document.size_bytes)} · {document.chunk_count} pieces ·{" "}
                  {formatDate(document.created_at)}
                  {document.status !== "ready" ? ` · ${document.status}` : ""}
                </span>
              </div>
              <button
                type="button"
                className={styles.secondaryButton}
                disabled={deletingId === document.id}
                onClick={() => void handleDelete(document)}
                aria-label={`Delete ${document.title}`}
              >
                {deletingId === document.id ? "Deleting…" : "Delete"}
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
