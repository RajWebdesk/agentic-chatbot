import { NextResponse, type NextRequest } from "next/server";
import { serverClient } from "../../../lib/supabase/server";

// Where Google sends the person back: swap the one-time code for a sign-in, then open the dashboard. The destination is
// fixed, so a crafted link cannot send anyone elsewhere.
export async function GET(request: NextRequest) {
  const code = request.nextUrl.searchParams.get("code");
  const server = serverClient(request);
  if (code && server) {
    const { error } = await server.supabase.auth.exchangeCodeForSession(code);
    if (!error) return server.finish(NextResponse.redirect(new URL("/dashboard", request.url)));
  }
  return NextResponse.redirect(new URL("/sign-in?problem=1", request.url));
}
