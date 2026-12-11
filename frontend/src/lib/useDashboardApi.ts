"use client";

import { useAuth } from "@clerk/nextjs";
import { useCallback } from "react";
import { dashboardFetch } from "./dashboardApi";

// `api<T>(path, init)`: a backend call made as the signed-in user. Stable between renders, so it can be an effect dependency.
export function useDashboardApi() {
  const { getToken } = useAuth();
  return useCallback(
    <T,>(path: string, init: RequestInit = {}, timeoutMs?: number) => dashboardFetch<T>(path, getToken, init, timeoutMs),
    [getToken],
  );
}

export function jsonInit(method: string, body?: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) };
}
