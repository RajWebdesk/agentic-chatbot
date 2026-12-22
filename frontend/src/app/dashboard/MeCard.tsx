"use client";

import { useAuth } from "@clerk/nextjs";
import { useEffect, useState } from "react";
import { dashboardFetch } from "../../lib/dashboardApi";

type Me = { id: string; email: string | null };

// Step 1 of Phase 7: proves that the backend accepts the Clerk token. The real pages (projects, settings, team ...) follow.
export default function MeCard() {
  const { getToken, isLoaded } = useAuth();
  const [me, setMe] = useState<Me | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    dashboardFetch<Me>("/api/me", getToken)
      .then((value) => !cancelled && setMe(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [isLoaded, getToken]);

  if (problem) return <p role="alert">{problem}</p>;
  if (!me) return <p className="muted">Checking your sign-in…</p>;
  return <p className="muted">Signed in{me.email ? ` as ${me.email}` : ""}.</p>;
}
