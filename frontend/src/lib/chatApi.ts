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

export function sendMessage(message: string, conversationId: string | null): Promise<SendResult> {
  return request<SendResult>("/api/chat", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      message,
      ...(conversationId ? { conversation_id: conversationId } : {}),
    }),
  });
}

export async function getHistory(conversationId: string): Promise<ChatMessage[]> {
  const data = await request<{ messages: ChatMessage[] }>(
    `/api/conversations/${encodeURIComponent(conversationId)}/messages`,
  );
  return data.messages;
}
