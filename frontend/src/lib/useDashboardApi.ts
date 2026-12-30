"use client";

import { useCallback } from "react";
import { getToken } from "./auth/client";
import { dashboardFetch, dashboardFile } from "./dashboardApi";

// `api<T>(path, init)`: a backend call made as the signed-in user. Stable between renders, so it can be an effect dependency.
export function useDashboardApi() {
  return useCallback(
    <T,>(path: string, init: RequestInit = {}, timeoutMs?: number) => dashboardFetch<T>(path, getToken, init, timeoutMs),
    [],
  );
}

export function useDashboardFile() {
  return useCallback((path: string) => dashboardFile(path, getToken), []);
}

export function jsonInit(method: string, body?: unknown): RequestInit {
  return { method, headers: { "Content-Type": "application/json" }, body: body === undefined ? undefined : JSON.stringify(body) };
}
