// The Supabase project the dashboard signs in with. Both values are public: they are built into the browser code.
// (NEXT_PUBLIC_ variables must be written out in full like this, or Next.js does not put them in the browser.)
export function supabaseSettings(): { url: string; key: string } | null {
  const url = process.env.NEXT_PUBLIC_SUPABASE_URL;
  const key = process.env.NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY;
  return url && key ? { url, key } : null;
}

// The sign-in cookies travel only over https once the site is live.
export const cookieOptions = { secure: process.env.NODE_ENV === "production" };
