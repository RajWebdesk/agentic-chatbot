"use client";

import { useEffect, useState } from "react";
import { useDashboardApi } from "../../lib/useDashboardApi";
import { useSignedIn } from "../../lib/useSignedIn";

type Me = { id: string; email: string | null };

// Shows that the backend accepts this sign-in.
export default function MeCard() {
  const api = useDashboardApi();
  const { isLoaded } = useSignedIn();
  const [me, setMe] = useState<Me | null>(null);
  const [problem, setProblem] = useState<string | null>(null);

  useEffect(() => {
    if (!isLoaded) return;
    let cancelled = false;
    api<Me>("/api/me")
      .then((value) => !cancelled && setMe(value))
      .catch((error: Error) => !cancelled && setProblem(error.message));
    return () => {
      cancelled = true;
    };
  }, [api, isLoaded]);

  if (problem) return <p role="alert">{problem}</p>;
  if (!me) return <p className="muted">Checking your sign-in…</p>;
  return <p className="muted">Signed in{me.email ? ` as ${me.email}` : ""}.</p>;
}
