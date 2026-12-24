"use client";

import { useSearchParams } from "next/navigation";
import { useState } from "react";
import { browserClient } from "../../lib/supabase/client";

// Which "Continue with ..." buttons to show. Add a provider here (NEXT_PUBLIC_SIGN_IN_PROVIDERS="google,facebook") only
// after switching it on in Supabase.
const NAMES = { google: "Google", facebook: "Facebook", github: "GitHub", azure: "Microsoft" } as const;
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
    const supabase = browserClient();
    if (!supabase) {
      setProblem("Sign-in is not set up on this site.");
      return;
    }
    setBusy(true);
    setProblem(null);
    const { error } = await supabase.auth.signInWithOAuth({
      provider,
      options: { redirectTo: `${window.location.origin}/auth/callback` },
    });
    if (error) {
      setProblem("Could not start sign-in. Try again.");
      setBusy(false);
    }
    // otherwise the browser is now leaving for the provider's page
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
