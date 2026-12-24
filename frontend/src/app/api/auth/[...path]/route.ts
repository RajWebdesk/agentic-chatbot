import { NextResponse, type NextRequest } from "next/server";
import { neonAuth } from "../../../../lib/auth/server";

// Sign-in calls from the browser, passed through to Neon Auth.
type Context = { params: Promise<{ path: string[] }> };
type Method = "GET" | "POST" | "PUT" | "DELETE" | "PATCH";

function pass(method: Method) {
  return async (request: NextRequest, context: Context) => {
    const auth = neonAuth();
    if (!auth) return NextResponse.json({ message: "Sign-in is not set up on this site." }, { status: 503 });
    return auth.handler()[method](request, context);
  };
}

export const GET = pass("GET");
export const POST = pass("POST");
export const PUT = pass("PUT");
export const DELETE = pass("DELETE");
export const PATCH = pass("PATCH");
