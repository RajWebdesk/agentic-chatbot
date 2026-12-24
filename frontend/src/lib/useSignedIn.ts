"use client";

import { authClient } from "./auth/client";

export type SignedIn = { isLoaded: boolean; isSignedIn: boolean; email: string | null };

// Who the browser thinks is signed in. Only for showing the right things: the backend checks every request itself.
export function useSignedIn(): SignedIn {
  const { data, isPending } = authClient.useSession();
  return { isLoaded: !isPending, isSignedIn: Boolean(data?.user), email: data?.user.email ?? null };
}
