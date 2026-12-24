"use client";

import { createAuthClient } from "@neon/auth/next";

// The browser side. It talks to this site's own /api/auth, which passes the calls on to Neon.
export const authClient = createAuthClient();

// The access token the backend checks. It lasts 15 minutes, so it is kept in memory and fetched again shortly before it
// ends. Never stored anywhere.
let cached: { token: string; endsAt: number } | null = null;

function endOf(token: string): number {
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    return (JSON.parse(atob(part)) as { exp: number }).exp * 1000;
  } catch {
    return 0;
  }
}

export function forgetToken(): void {
  cached = null;
}

export async function getToken(): Promise<string | null> {
  if (cached && cached.endsAt - Date.now() > 60_000) return cached.token;
  try {
    const response = await fetch("/api/auth/token", { cache: "no-store", credentials: "same-origin" });
    const body = response.ok ? ((await response.json()) as { token?: unknown }) : null;
    cached = typeof body?.token === "string" ? { token: body.token, endsAt: endOf(body.token) } : null;
  } catch {
    cached = null;
  }
  return cached?.token ?? null;
}
