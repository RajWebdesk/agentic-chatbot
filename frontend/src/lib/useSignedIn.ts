"use client";

import { useEffect, useState } from "react";
import { browserClient } from "./supabase/client";

export type SignedIn = { isLoaded: boolean; isSignedIn: boolean; email: string | null };

// Who the browser thinks is signed in. Only for showing the right things: the backend checks every request itself.
export function useSignedIn(): SignedIn {
  const [state, setState] = useState<SignedIn>({ isLoaded: false, isSignedIn: false, email: null });
  useEffect(() => {
    const supabase = browserClient();
    if (!supabase) return;
    const { data } = supabase.auth.onAuthStateChange((_event, session) => {
      setState({ isLoaded: true, isSignedIn: session !== null, email: session?.user.email ?? null });
    });
    return () => data.subscription.unsubscribe();
  }, []);
  return state;
}
