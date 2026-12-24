import { createNeonAuth } from "@neon/auth/next/server";

// The server side of Neon Auth (decision D-097): it passes sign-in calls through to Neon and keeps the sign-in cookie on
// this site's own address. Both settings are server-only (no NEXT_PUBLIC_ prefix): NEON_AUTH_BASE_URL is the project's
// "Auth URL", NEON_AUTH_COOKIE_SECRET is 32+ random characters you make yourself. Null when sign-in is not set up, so the
// site still builds and runs without them.
let auth: ReturnType<typeof createNeonAuth> | null = null;

export function neonAuth() {
  const baseUrl = process.env.NEON_AUTH_BASE_URL;
  const secret = process.env.NEON_AUTH_COOKIE_SECRET;
  if (!baseUrl || !secret || secret.length < 32) return null;
  auth ??= createNeonAuth({ baseUrl, cookies: { secret } });
  return auth;
}
