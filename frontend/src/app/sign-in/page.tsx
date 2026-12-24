import type { Metadata } from "next";
import { Suspense } from "react";
import "../dashboard/dashboard.css";
import SignInButtons from "./SignInButtons";

export const metadata: Metadata = {
  title: "Sign in - Central AI Commerce Assistant",
};

export default function SignInPage() {
  return (
    <div className="dash signin">
      <main className="signin-box stack">
        <h1>Sign in</h1>
        <p className="muted">Manage your shop assistant.</p>
        <Suspense fallback={null}>
          <SignInButtons />
        </Suspense>
      </main>
    </div>
  );
}
