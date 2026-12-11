# Phase 7 design: dashboard and project management

Status: **Agreed 2026-12-11. Steps 1 to 7 are built (login check, `users`, `/api/me`, sign-in pages; project list, create, switch, settings; team; knowledge; store; read-only conversations, usage and AI settings), neither yet checked live because the Clerk keys are not set up; the rest is not.** Decision behind it: D-082 (hosted login with Clerk,
answers D-007). Builds on Phase 6: roles (D-076, D-080), the development-only project API (D-075) and the temporary
`X-Dev-User-Id` header, which this phase replaces.

## 1. Goal

An authorized owner or admin manages their project and chatbot (settings, websites, team, knowledge, store, conversations,
usage) without editing the database. Staff can look but not change. Nobody sees a project they do not belong to.

## 2. Login with Clerk (D-082)

- **Clerk owns:** sign-up, sign-in, password reset, email verification, MFA and the sign-in screens. We store no passwords.
- **Browser to backend:** the dashboard sends Clerk's session token as `Authorization: Bearer <token>`. The backend verifies it
  (signature against Clerk's public keys, expiry, issuer, and the allowed browser origin `azp`). Keys are fetched and kept
  briefly in memory; nothing secret is needed to VERIFY tokens.
- **Our own user id:** a new table `users` (migration 0009: `id` uuid, `clerk_user_id` unique, `email`, `created_at`). The first
  valid login creates the row. `project_members.user_id` keeps pointing at OUR uuid, so Phase 6 code and tests do not change
  and a later provider switch only re-maps `clerk_user_id`.
- **One seam:** `get_dev_user_id` in `app/deps.py` becomes `get_current_user_id` (token, then users row). Every endpoint
  already takes the user from that one dependency and runs `authorize()`. The `X-Dev-User-Id` header stays available ONLY in
  development and tests (so tests need no Clerk), and is refused anywhere else.
- **No longer development-only:** with real login, the project endpoints stop answering 403 outside development (D-075 ends).
  Until the deployment phase the app still runs locally only (D-023).
- **Fail closed:** missing or bad token: 401. Clerk not configured: 503, never "let everyone in".
- **Secrets:** the Next.js side needs Clerk's publishable key AND secret key, both in `frontend/.env.local` (the secret key has
  no `NEXT_PUBLIC_` prefix, so it never reaches the browser). The backend needs only the issuer address (`CLERK_ISSUER` in
  `backend/.env`), which is not secret. The owner creates the Clerk account and pastes the keys into those ignored files; they are never sent in chat.

## 3. Joining a project

A project owner or admin invites by email. Two designs; recommended first:

1. **Invite by email, claimed at first login (recommended):** a `project_invites` row (project, email, role, invited_by,
   expires). When a person signs in with a verified email that has an open invite, a membership is created. Needs the verified
   email from Clerk (stored on `users`). Invites are single-use, expire, and are cancellable. An admin cannot invite an owner.
2. Add by user id only: no email handling, but unusable for real people.

The first project: a signed-in user with no project can create one and becomes its owner (already built, D-080).

Built as designed (step 3): `project_invites` (migration 0010), matched by lower-cased email; accepted only when Clerk's session
token carries `email_verified: true` (add that claim next to `email` in Clerk's "Customize session token"; the exact shortcode
must be checked in Clerk's docs, and until then no invite is accepted: fail safe). No email is sent yet: the inviter tells the
person to sign up.

## 4. New and changed backend pieces

| Piece | Change |
|---|---|
| Migration 0009 | `users`, `project_invites` (SQL shown to the owner before applying) |
| `app/auth.py` (new) | verify the Clerk token, find or create the user, small key cache |
| `app/deps.py` | `get_current_user_id`; the dev header only in development |
| Project API | `GET /api/me`; invite endpoints; project list already shows only the caller's projects |
| Knowledge API | moves from the Default project to the project in the URL, behind `authorize()` (permission `MANAGE_KNOWLEDGE` exists) |
| Store connection | owner/admin connect and disconnect a Shopify store from the dashboard (task 7.14); token only goes browser to backend over HTTPS, is encrypted at once, never returned |
| Conversations | read-only endpoints for the project's conversations (open question 1) |
| Usage | totals per project from `usage_records` (read only) |
| CORS | allow `Authorization`, and `PATCH` for the dashboard |

## 5. Dashboard (Next.js, under `/dashboard`)

Pages in build order: sign-in (Clerk), layout with project switcher (only the caller's projects), project list and
create, project settings, team and invites, knowledge base, integrations (store), conversations, AI configuration, usage.
The project in the URL is checked by the backend on every call; the browser's "current project" is only a convenience.
The existing chat test page and `/knowledge` page stay for development.

## 6. Build order (each step ends with tests and the owner's review)

1. Clerk token check, `users` table, `get_current_user_id`, `GET /api/me`, sign-in page and an empty dashboard shell (7.1, 7.2).
2. Project list, create, switch and settings (7.3, 7.4, 7.5).
3. Team, invites and role controls (7.10).
4. Knowledge base UI and its backend move to per-project, permission-checked endpoints (7.7).
5. Integrations: the store connection flow (7.6, 7.14).
6. Conversations and usage views (7.8, 7.11); AI configuration and model view without secrets (7.9, 7.12).
7. Permission and boundary tests across the dashboard (7.13) and docs.

## 7. Open questions: ANSWERED 2026-12-11 (the owner accepted all four recommendations)

Staff may read conversations (read-only); the verified email is kept on `users`; sign-in is email and password with email
verification (MFA before real customers); the owner creates the Clerk account and pastes the keys into ignored `.env` files.
Migration plan changed: 0009 holds only `users` (step 1); `project_invites` comes with step 3 as 0010.

(Original questions, for the record.)

1. May `staff` read conversation text? Recommended: yes, read-only (they handle support); it contains customer messages, so
   it is never exported and never shown to people outside the project.
2. Keep the verified email on our `users` table (needed for invites)? Recommended: yes, email only; no name, no phone.
3. Which sign-in methods in Clerk: email and password only, or also Google? Recommended: email and password plus email
   verification; add MFA before real customers.
4. Clerk account: the owner creates it (free tier is enough) and pastes the keys into the ignored `.env` files.
