// Address of the backend API. NEXT_PUBLIC_ variables are visible in the browser,
// so only put non-secret values (like this URL) in them.
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export type CheckResult =
  | { state: "ok"; detail: string }
  | { state: "error"; detail: string };

// Calls a backend health endpoint and turns the outcome into a simple result.
// A timeout stops the page from waiting forever if the backend is down.
export async function checkEndpoint(
  path: string,
  describe: (body: Record<string, string>) => string,
): Promise<CheckResult> {
  try {
    const response = await fetch(`${API_URL}${path}`, {
      cache: "no-store",
      signal: AbortSignal.timeout(10_000),
    });
    if (!response.ok) {
      return { state: "error", detail: `Server answered HTTP ${response.status}` };
    }
    return { state: "ok", detail: describe(await response.json()) };
  } catch {
    return { state: "error", detail: "Could not reach the backend" };
  }
}
