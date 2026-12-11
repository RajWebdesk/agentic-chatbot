import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";

// Dashboard login (Phase 7, D-082). Only the dashboard and the sign-in pages go through Clerk; the chat test page and
// the knowledge page are untouched. The backend still checks every token itself: this only keeps signed-out people
// from seeing the dashboard pages.
const isDashboard = createRouteMatcher(["/dashboard(.*)"]);

export default clerkMiddleware(async (auth, request) => {
  if (isDashboard(request)) {
    await auth.protect();
  }
});

export const config = {
  matcher: ["/dashboard/:path*", "/sign-in/:path*", "/sign-up/:path*"],
};
