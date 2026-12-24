import { NextResponse, type NextRequest } from "next/server";
import { neonAuth } from "./lib/auth/server";

// Dashboard login with Neon Auth (decisions D-082, D-097). Only the dashboard goes through here; the chat test page is
// untouched. It finishes the sign-in when Google sends the person back, keeps the cookie fresh and sends signed-out people
// to the sign-in page. The backend still checks every token itself.
export async function proxy(request: NextRequest) {
  const auth = neonAuth();
  if (!auth) return NextResponse.redirect(new URL("/sign-in", request.url)); // not set up: the dashboard stays closed
  return auth.middleware({ loginUrl: "/sign-in" })(request);
}

export const config = {
  matcher: ["/dashboard/:path*"],
};
