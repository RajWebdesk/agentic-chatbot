import { ClerkProvider } from "@clerk/nextjs";
import type { ReactNode } from "react";

// Clerk is added only around the dashboard and sign-in pages, so the older chat and knowledge pages keep working
// without any Clerk keys. Render this inside <Suspense>: it reads the request (cacheComponents is on).
export function ClerkShell({ children }: { children: ReactNode }) {
  return <ClerkProvider>{children}</ClerkProvider>;
}
