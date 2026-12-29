// Address of the backend API. NEXT_PUBLIC_ variables are visible in the browser,
// so only put non-secret values (like this URL) in them.
export const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";
