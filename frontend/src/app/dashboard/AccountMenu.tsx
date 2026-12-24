"use client";

import { browserClient } from "../../lib/supabase/client";
import { useSignedIn } from "../../lib/useSignedIn";

export default function AccountMenu() {
  const { isSignedIn, email } = useSignedIn();
  if (!isSignedIn) return null;

  async function signOut() {
    await browserClient()?.auth.signOut({ scope: "local" }); // this browser only
    // A full load on purpose, so nothing from the old sign-in stays in memory or on screen.
    // eslint-disable-next-line @next/next/no-location-assign-relative-destination
    window.location.assign("/sign-in");
  }

  return (
    <div className="account">
      {email && <span className="account-email">{email}</span>}
      <button type="button" onClick={signOut}>
        Sign out
      </button>
    </div>
  );
}
