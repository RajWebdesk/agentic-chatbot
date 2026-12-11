import { SignUp } from "@clerk/nextjs";
import { Suspense } from "react";
import { ClerkShell } from "../../ClerkShell";

export default function SignUpPage() {
  return (
    <Suspense fallback={null}>
      <ClerkShell>
        <main style={{ display: "grid", placeItems: "center", minHeight: "100vh" }}>
          <SignUp />
        </main>
      </ClerkShell>
    </Suspense>
  );
}
