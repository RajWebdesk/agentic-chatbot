import { NextResponse, type NextRequest } from "next/server";
import { serverClient } from "./lib/supabase/server";

// Dashboard login with Supabase Auth (decisions D-082, D-096). Only the dashboard and the sign-in page go through here;
// the chat test page is untouched. The backend still checks every token itself: this only keeps signed-out people from
// seeing the dashboard pages, and keeps the sign-in cookie fresh.
export async function proxy(request: NextRequest) {
  const server = serverClient(request);
  const signInPage = request.nextUrl.pathname.startsWith("/sign-in");
  if (!server) {
    // Sign-in is not set up: the sign-in page says so, and the dashboard stays closed.
    return signInPage ? NextResponse.next() : NextResponse.redirect(new URL("/sign-in", request.url));
  }
  const { data } = await server.supabase.auth.getClaims(); // verifies the token; refreshes it when it has expired
  const signedIn = Boolean(data?.claims);
  if (signedIn && signInPage) return server.finish(NextResponse.redirect(new URL("/dashboard", request.url)));
  if (!signedIn && !signInPage) return server.finish(NextResponse.redirect(new URL("/sign-in", request.url)));
  return server.finish(NextResponse.next({ request }));
}

export const config = {
  matcher: ["/dashboard/:path*", "/sign-in/:path*"],
};
