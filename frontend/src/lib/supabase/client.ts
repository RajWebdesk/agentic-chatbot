import { createBrowserClient } from "@supabase/ssr";
import { cookieOptions, supabaseSettings } from "./config";

// The browser's Supabase client (the library hands back the same one each time). Null when sign-in is not set up.
export function browserClient() {
  const settings = supabaseSettings();
  return settings ? createBrowserClient(settings.url, settings.key, { cookieOptions }) : null;
}
