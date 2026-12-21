import { API_URL } from "./api";

export type Role = "user" | "assistant";

// A product the assistant named, with facts taken from the store (never from the AI).
export type ProductCard = {
  id: string;
  title: string;
  price_display: string;
  in_stock: boolean;
  url: string;
  image_url: string | null;
};

// What kind of reply this is (decided by the backend, plan task 3.12).
export type Reply = {
  kind: "answer" | "clarification" | "product_results" | "tool_failure" | "notice" | "action_outcome";
  products: ProductCard[];
  error_code: string | null;
};

export type ChatMessage = {
  id: number;
  role: Role;
  content: string;
  created_at: string;
  reply?: Reply | null; // only on assistant messages
};

export type SendResult = {
  conversation_id: string;
  user_message: ChatMessage;
  assistant_message: ChatMessage;
};

// Must match MAX_MESSAGE_CHARS on the backend (the backend is the real gatekeeper;
// this only gives instant feedback).
export const MAX_MESSAGE_CHARS = 2000;

// An error with text that is safe and kind to show a customer.
export class ChatApiError extends Error {
  readonly status: number | null;
  constructor(message: string, status: number | null) {
    super(message);
    this.name = "ChatApiError";
    this.status = status;
  }
}

// The backend can wait up to ~30 s for the AI, plus one retry, so wait a bit longer.
const REQUEST_TIMEOUT_MS = 70_000;

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      cache: "no-store",
      signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
    });
  } catch {
    throw new ChatApiError(
      "Could not reach the server. Check your connection and try again.",
      null,
    );
  }

  if (response.ok) {
    return (await response.json()) as T;
  }

  // The backend sends {"detail": "..."} with safe, generic text for AI and 404 errors.
  let detail: unknown = null;
  try {
    detail = (await response.json())?.detail;
  } catch {
    // body was not JSON; fall through to the generic text below
  }
  if (response.status === 422) {
    throw new ChatApiError("Your message could not be sent. Please check it and try again.", 422);
  }
  throw new ChatApiError(
    typeof detail === "string" ? detail : "Something went wrong. Please try again.",
    response.status,
  );
}

// --- Visitor session (Phase 6, D-073) ---------------------------------------------------------------
// The page asks the backend for an anonymous session using the project's PUBLIC widget id (the backend also checks
// that this website is allowed). The signed token it returns is kept in this browser and sent with every chat call.
// It is not a password and holds no personal data; the backend decides which project it belongs to.
const WIDGET_ID = process.env.NEXT_PUBLIC_WIDGET_ID ?? "";
// The widget id is part of the key, so pointing this page at a different project never reuses another project's session.
const SESSION_STORAGE_KEY = `chat.sessionToken.${WIDGET_ID}`;

function clearSession(): void {
  window.localStorage.removeItem(SESSION_STORAGE_KEY);
}

// Several calls can need a session at the same moment (the page loads history while the first message is sent):
// they share ONE request instead of each creating a session.
let sessionRequest: Promise<string> | null = null;

async function createSession(): Promise<string> {
  const created = await request<{ session_token: string }>("/api/session", {
    method: "POST",
    headers: { "X-Widget-Id": WIDGET_ID },
  });
  window.localStorage.setItem(SESSION_STORAGE_KEY, created.session_token);
  return created.session_token;
}

async function ensureSession(): Promise<string> {
  const saved = window.localStorage.getItem(SESSION_STORAGE_KEY);
  if (saved) {
    return saved;
  }
  if (!WIDGET_ID) {
    throw new ChatApiError("The chat is not set up yet. Please try again later.", null);
  }
  sessionRequest ??= createSession().finally(() => {
    sessionRequest = null;
  });
  return sessionRequest;
}

// Runs a chat call with the session token. If the backend says the session has ended (401), a new session is started
// and the call is tried once more.
async function withSession<T>(path: string, init: RequestInit & { headers?: Record<string, string> }): Promise<T> {
  for (let attempt = 0; ; attempt++) {
    const token = await ensureSession();
    try {
      return await request<T>(path, { ...init, headers: { ...init.headers, "X-Session-Token": token } });
    } catch (error) {
      if (error instanceof ChatApiError && error.status === 401 && attempt === 0) {
        clearSession();
        continue;
      }
      throw error;
    }
  }
}

export function sendMessage(message: string, conversationId: string | null): Promise<SendResult> {
  return withSession<SendResult>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      ...(conversationId ? { conversation_id: conversationId } : {}),
    }),
  });
}

export async function getHistory(conversationId: string): Promise<ChatMessage[]> {
  const data = await withSession<{ messages: ChatMessage[] }>(
    `/api/conversations/${encodeURIComponent(conversationId)}/messages`,
    {},
  );
  return data.messages;
}
