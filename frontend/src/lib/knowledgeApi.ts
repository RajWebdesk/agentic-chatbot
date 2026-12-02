import { API_URL } from "./api";

export type KnowledgeDocument = {
  id: string;
  filename: string;
  title: string;
  kind: "txt" | "pdf" | "docx";
  size_bytes: number;
  status: "processing" | "ready" | "failed";
  chunk_count: number;
  created_at: string;
};

// Must match KNOWLEDGE_MAX_FILE_BYTES on the backend (the backend is the real gatekeeper;
// this only gives instant feedback before a big file is sent).
export const MAX_FILE_BYTES = 10_000_000;
export const ACCEPTED_TYPES = ".txt,.pdf,.docx";

// An error with text that is safe and kind to show on the page.
export class KnowledgeApiError extends Error {
  readonly status: number | null;
  constructor(message: string, status: number | null) {
    super(message);
    this.name = "KnowledgeApiError";
    this.status = status;
  }
}

// Reading, splitting and embedding a big file takes a while, so wait longer than for chat.
const REQUEST_TIMEOUT_MS = 120_000;

async function request(path: string, init?: RequestInit): Promise<Response> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      cache: "no-store",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch {
    throw new KnowledgeApiError("Could not reach the server. Check your connection and try again.", null);
  }
  if (response.ok) {
    return response;
  }
  // The backend sends {"detail": "..."} with text that is safe to show.
  let detail: unknown = null;
  try {
    detail = (await response.json())?.detail;
  } catch {
    // body was not JSON; fall through to the generic text below
  }
  throw new KnowledgeApiError(
    typeof detail === "string" ? detail : "Something went wrong. Please try again.",
    response.status,
  );
}

export async function listDocuments(): Promise<KnowledgeDocument[]> {
  const response = await request("/api/knowledge/documents");
  return ((await response.json()) as { documents: KnowledgeDocument[] }).documents;
}

// The file is sent as the raw request body; its name travels in the address.
export async function uploadDocument(file: File): Promise<KnowledgeDocument> {
  const response = await request(`/api/knowledge/documents?filename=${encodeURIComponent(file.name)}`, {
    method: "POST",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
  return (await response.json()) as KnowledgeDocument;
}

export async function deleteDocument(id: string): Promise<void> {
  await request(`/api/knowledge/documents/${encodeURIComponent(id)}`, { method: "DELETE" });
}
