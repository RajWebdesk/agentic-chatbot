import { SignIn } from "@clerk/nextjs";
import { Suspense } from "react";
import { ClerkShell } from "../../ClerkShell";

export default function SignInPage() {
  return (
    <Suspense fallback={null}>
      <ClerkShell>
        <main style={{ display: "grid", placeItems: "center", minHeight: "100vh" }}>
          <SignIn />
        </main>
      </ClerkShell>
    </Suspense>
  );
}
