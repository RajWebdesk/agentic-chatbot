"use client";

import { useCallback } from "react";
import { dashboardFetch } from "./dashboardApi";
import { browserClient } from "./supabase/client";

// The current Supabase access token (refreshed when needed), or null when signed out.
export async function getToken(): Promise<string | null> {
  const supabase = browserClient();
  if (!supabase) return null;
  const { data } = await supabase.auth.getSession();
  return data.session?.access_token ?? null;
}

// `api<T>(path, init)`: a backend call made as the signed-in user. Stable between renders, so it can be an effect dependency.
export function useDashboardApi() {
  return useCallback(
    <T,>(path: string, init: RequestInit = {}, timeoutMs?: number) => dashboardFetch<T>(path, getToken, init, timeoutMs),
    [],
  );
}

export function jsonInit(method: string, body?: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) };
}
