import { createServerClient, type CookieOptions } from "@supabase/ssr";
import type { NextRequest, NextResponse } from "next/server";
import { cookieOptions, supabaseSettings } from "./config";

// A Supabase client for one request on the server (the proxy and the sign-in callback). Cookies it changes (a refreshed
// or new sign-in) are collected, and `finish` writes them onto whichever response is finally sent.
export function serverClient(request: NextRequest) {
  const settings = supabaseSettings();
  if (!settings) return null;
  const changed: { name: string; value: string; options: CookieOptions }[] = [];
  const extraHeaders: Record<string, string> = {};
  const supabase = createServerClient(settings.url, settings.key, {
    cookieOptions,
    cookies: {
      getAll: () => request.cookies.getAll(),
      setAll: (cookies, headers) => {
        for (const cookie of cookies) {
          request.cookies.set(cookie.name, cookie.value); // so the page being rendered sees the new value
          changed.push(cookie);
        }
        Object.assign(extraHeaders, headers); // "do not cache" headers, so no cache ever stores a sign-in cookie
      },
    },
  });
  function finish(response: NextResponse): NextResponse {
    for (const { name, value, options } of changed) response.cookies.set(name, value, options);
    for (const [name, value] of Object.entries(extraHeaders)) response.headers.set(name, value);
    return response;
  }
  return { supabase, finish };
}
