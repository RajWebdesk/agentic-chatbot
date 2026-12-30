import { API_URL } from "./api";

// Calls the backend as the signed-in dashboard user: the Neon Auth access token goes in the Authorization header.
// The backend verifies it on every call and decides what this person may see; nothing here is trusted.
export class DashboardApiError extends Error {
  readonly status: number | null;
  constructor(message: string, status: number | null) {
    super(message);
    this.name = "DashboardApiError";
    this.status = status;
  }
}

type GetToken = () => Promise<string | null>;

// The server rejects a bad value with a list of {field, reason}: show those words, not "something went wrong".
function describeProblems(detail: unknown): string | null {
  if (typeof detail === "string") return detail;
  if (!Array.isArray(detail)) return null;
  const lines = detail.slice(0, 3).flatMap((item: { loc?: unknown[]; msg?: unknown }) => {
    if (typeof item?.msg !== "string") return [];
    const field = String(item.loc?.[item.loc.length - 1] ?? "").replace(/^chatbot_/, "assistant_").replace(/_/g, " ");
    const reason = item.msg.replace(/^Value error, /, "");
    return [field ? `${field.charAt(0).toUpperCase()}${field.slice(1)}: ${reason}` : reason];
  });
  return lines.length ? lines.join(". ") : null;
}

async function call(path: string, getToken: GetToken, init: RequestInit, timeoutMs: number): Promise<Response> {
  const token = await getToken();
  if (!token) throw new DashboardApiError("Please sign in again.", 401);
  let response: Response;
  try {
    response = await fetch(`${API_URL}${path}`, {
      ...init,
      headers: { ...(init.headers ?? {}), Authorization: `Bearer ${token}` },
      signal: AbortSignal.timeout(timeoutMs),
    });
  } catch {
    throw new DashboardApiError("Could not reach the server. Try again in a moment.", null);
  }
  if (!response.ok) {
    let detail = "Something went wrong. Try again.";
    try {
      const body = (await response.json()) as { detail?: unknown };
      detail = describeProblems(body.detail) ?? detail;
    } catch {
      // keep the generic text
    }
    throw new DashboardApiError(detail, response.status);
  }
  return response;
}

export async function dashboardFetch<T>(
  path: string,
  getToken: GetToken,
  init: RequestInit = {},
  // A free backend that has gone to sleep takes about a minute to answer its first call (the chat widget waits as long).
  timeoutMs = 70_000,
): Promise<T> {
  const response = await call(path, getToken, init, timeoutMs);
  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

// A file a customer sent. It cannot be a plain link: the download needs the sign-in token in a header.
export async function dashboardFile(path: string, getToken: GetToken): Promise<Blob> {
  return (await call(path, getToken, {}, 70_000)).blob();
}

// ---- shapes returned by the project endpoints (backend: app/project_schemas.py) ----

export type Role = "owner" | "admin" | "staff";

export type ProjectListItem = {
  id: string;
  name: string;
  public_widget_id: string;
  status: "active" | "suspended";
  created_at: string;
  updated_at: string;
  my_role: Role;
};

export type ProjectSettings = {
  business_name: string | null;
  support_email: string | null;
  chatbot_name: string | null;
  greeting: string | null;
  project_instructions: string | null;
  ai_temperature: number | null;
  ai_top_p: number | null;
  knowledge_similarity_cutoff: number | null;
  knowledge_top_k: number | null;
  enable_order_tools: boolean;
  enable_cart_tools: boolean;
  updated_at: string;
};

export type ProjectOrigin = { id: number; origin: string; created_at: string };

export type ProjectDetail = ProjectListItem & { settings: ProjectSettings; origins: ProjectOrigin[] };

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

// Must match KNOWLEDGE_MAX_FILE_BYTES on the backend (the backend is the real gatekeeper; this only gives instant feedback).
export const MAX_FILE_BYTES = 10_000_000;
export const ACCEPTED_TYPES = ".txt,.pdf,.docx";

export type StoreState = {
  connected: boolean;
  platform: string | null;
  shop_domain: string | null;
  status: "active" | "disabled" | null;
  shop_name: string | null;
  updated_at: string | null;
};

// What each role may do. This only decides which buttons to show; the backend checks every request itself (D-076).
export const canEdit = (role: Role) => role === "owner" || role === "admin";
export const canManageProject = (role: Role) => role === "owner";

export type Member = { user_id: string; role: Role; created_at: string; email: string | null };
export type Invite = { id: string; email: string; role: Role; created_at: string; expires_at: string };

// Which roles a person may hand out or touch (decision D-080): an admin never deals with owners. Display only.
export const assignableRoles = (role: Role): Role[] => (role === "owner" ? ["owner", "admin", "staff"] : ["admin", "staff"]);
export const canTouch = (actor: Role, target: Role) => canEdit(actor) && (actor === "owner" || target !== "owner");

// Who a chat belongs to, without personal details: a code per browser, and the orders that visitor proved are theirs.
export type Customer = { id: string; name: string | null; email: string | null };

export type Visitor = { visitor_code: string | null; verified_orders: string[]; customer: Customer | null };

export type IdentityState = { available: boolean; enabled: boolean; last_confirmed_at: string | null };
export type ConversationItem = Visitor & {
  id: string;
  status: string;
  created_at: string;
  updated_at: string;
  message_count: number;
  preview: string;
};
export type ConversationPage = { conversations: ConversationItem[]; next_before: string | null };
export type ToolRun = { tool_name: string; ok: boolean; error_code: string | null; duration_ms: number };
export type ConversationMessage = { id: number; role: "user" | "assistant"; content: string; created_at: string; tools: ToolRun[] };
export type ConversationAttachment = { id: string; message_id: number; filename: string; content_type: string; size_bytes: number };
export type ConversationDetail = Visitor & {
  id: string;
  status: string;
  created_at: string;
  updated_at: string;
  messages: ConversationMessage[];
  attachments: ConversationAttachment[];
};

export type UsageSummary = {
  days: number;
  replies: number;
  conversations: number;
  model_calls: number;
  tool_calls: number;
  input_tokens: number;
  output_tokens: number;
  average_latency_ms: number | null;
  estimated_cost_usd: number | null;
  guard: Record<string, number>;
  per_day: { day: string; replies: number; input_tokens: number; output_tokens: number }[];
};

export type AIConfig = {
  provider: string;
  model: string | null;
  temperature: number | null;
  temperature_source: string;
  top_p: number | null;
  top_p_source: string;
  knowledge_snippets: number;
  knowledge_snippets_source: string;
  knowledge_cutoff: number;
  knowledge_cutoff_source: string;
  max_output_tokens: number;
  history_messages: number;
  free_key_notice: boolean;
};

export type SupportRequestItem = {
  id: string;
  reason: string;
  status: "open" | "handled";
  created_at: string;
  handled_at: string | null;
  conversation_id: string | null;
};
export type ReturnRequestItem = {
  id: string;
  order_number: string;
  reason: string;
  created_at: string;
  reviewed_at: string | null;
  conversation_id: string | null;
};
