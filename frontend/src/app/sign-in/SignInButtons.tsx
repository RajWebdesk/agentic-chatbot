"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { authClient } from "../../lib/auth/client";

// Which "Continue with ..." buttons to show. Add a provider here (NEXT_PUBLIC_SIGN_IN_PROVIDERS="google,github") only
// after switching it on in Neon Auth.
const NAMES = { google: "Google", github: "GitHub", microsoft: "Microsoft", apple: "Apple" } as const;
type Provider = keyof typeof NAMES;
const PROVIDERS = (process.env.NEXT_PUBLIC_SIGN_IN_PROVIDERS ?? "google")
  .split(",")
  .map((name) => name.trim())
  .filter((name): name is Provider => name in NAMES);

export default function SignInButtons() {
  const failed = useSearchParams().has("problem");
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function signIn(provider: Provider) {
    setBusy(true);
    setProblem(null);
    const failure = "Could not start sign-in. Try again.";
    try {
      const { error } = await authClient.signIn.social({
        provider,
        callbackURL: `${window.location.origin}/dashboard`,
        errorCallbackURL: `${window.location.origin}/sign-in?problem=1`,
      });
      if (error) {
        setProblem(failure);
        setBusy(false);
      }
      // otherwise the browser is now leaving for the provider's page
    } catch {
      setProblem(failure);
      setBusy(false);
    }
  }

  const message = problem ?? (failed ? "Sign-in did not finish. Try again." : null);
  return (
    <div className="stack">
      {PROVIDERS.map((provider) => (
        <button key={provider} type="button" disabled={busy} onClick={() => signIn(provider)}>
          Continue with {NAMES[provider]}
        </button>
      ))}
      {message && <p role="alert">{message}</p>}
    </div>
  );
}
