# Phase 6 Design - Multi-Project and Tenant Isolation

Status: **Agreed 2026-12-07. Steps 1 to 4 are built (D-077, D-078, D-079, D-080); the rest is not.** Differences between this draft and what was built in step 2: the session token carries NO expiry (the database row decides, and can end a session early); sessions are created by a separate `POST /api/session` (the chat endpoints never create sessions); the browser's `Origin` header is required, and the dev page's origin is stored in `project_origins`. Decisions behind it: D-073
(visitor sessions), D-074 (Row-Level Security spike), D-075 (development-only project APIs), D-076 (memberships and
roles tested with fake users). Related plan tasks: 6.1 to 6.15.

## 1. Goal and the one rule

Many businesses (projects) share the platform. **The project for a request is always worked out by the backend from
trusted data, never from the request body and never by the AI.** Today `get_current_project_id()` in
`backend/app/deps.py` returns the Default project. Phase 6 replaces that one function with the trusted resolver
(section 4); every query already filters by project, so nothing else has to change shape.

## 2. Database changes (two migrations, each shown to the owner before it is applied)

### Migration 0007 - projects, settings, origins, members

| Table | Columns | Notes |
|---|---|---|
| `projects` (extended) | + `public_widget_id`, `status`, `updated_at` | `public_widget_id`: random, unguessable, unique, safe to show in the browser (for example `wid_` plus 22 URL-safe characters). The Default project gets one in the migration. `status`: `active` or `suspended` (a suspended project answers nothing) |
| `project_settings` | `project_id` (primary key and foreign key), `business_name`, `support_email`, `chatbot_name`, `greeting`, `project_instructions`, `ai_temperature`, `ai_top_p`, `knowledge_similarity_cutoff`, `knowledge_top_k`, `updated_at` | One row per project. Empty means "use the platform default" (the `.env` values today). `project_instructions` has a length cap and is added to the prompt BELOW the platform security rules, never above or instead of them (task 6.3) |
| `project_origins` | `id`, `project_id`, `origin` (for example `https://shop.example.com`), `created_at` | Websites allowed to use this project's widget. `origin` is **unique across the whole table**, so one website can never map to two projects. Stored in normal form (scheme, host, port; no path) |
| `project_members` | `project_id`, `user_id`, `role`, `created_at` | Primary key (`project_id`, `user_id`). `role` is checked: `owner`, `admin` or `staff`. `user_id` is a plain UUID for now: there is no users table until login exists (Phase 7, D-007), so there is no foreign key yet |

Platform identification (task 6.12) needs no new column: a project's platform, shop and credentials already come from
its single `store_connections` row (unique per project). The resolver loads that row for the resolved project, so the
platform and the credentials can never come from anywhere else.

### Migration 0008 - visitor sessions

| Change | Detail |
|---|---|
| New table `visitor_sessions` | `id` (random UUID), `project_id` (foreign key), `origin` (the website that created it, may be empty in development), `created_at`, `last_seen_at`, `expires_at`. Unique (`id`, `project_id`) so other tables can point at both together |
| `conversations.session_id` (new, nullable) | Composite foreign key (`session_id`, `project_id`) to `visitor_sessions`, so the database refuses a conversation attached to a session of another project |
| Existing conversations | The current 18 test conversations keep `session_id` empty. They cannot be reached through a session, which is the safe outcome. They are development leftovers |

## 3. Roles (task 6.10, tested with fake users until Phase 7)

| Permission | owner | admin | staff |
|---|---|---|---|
| View conversations and usage | yes | yes | yes |
| Upload and delete knowledge documents | yes | yes | no |
| Edit project settings and allowed origins | yes | yes | no |
| Connect or change the store connection | yes | yes | no |
| Add, remove and change members | yes | yes (not owners) | no |
| Rotate the widget id, suspend or delete the project | yes | no | no |

A user with no membership in a project gets "not found", not "forbidden", so project ids are not revealed.
The checks are one backend function used by every management endpoint, with tests for each cell of the table.

## 4. The trusted resolver (tasks 6.4, 6.5, 6.6)

Every customer-facing request carries a widget id (header `X-Widget-Id`) and, after the first request, a session token.
The browser also sends its `Origin` header automatically; the backend compares it with the project's allowed origins.

1. **Session token present:** verify the signature and expiry, load the session, take the project from the SESSION. If a
   widget id is also sent and names a different project, answer 403 (mismatch).
2. **No token (first request):** look up the project by `public_widget_id`; require `status = active`; require the
   request `Origin` to be one of the project's `project_origins` (in development, `http://localhost:3000` is added to
   the Default project, so the chat page keeps working). Create a `visitor_sessions` row and return a token.
3. The result is a small **project context** assembled on the backend only: project id, settings, platform and the
   store connection, plus the session id. The AI and the request body never supply any of it.

**Session token (D-073):** a signed value carrying the session id, the project id and an expiry, no personal data. The
signing secret is a new key in `backend/.env` (`SESSION_SIGNING_KEY`), never committed and never sent to the browser.
Default lifetime proposed: 30 days of inactivity (the dashboard can shorten it later). Chat and history requests
without a valid token are refused. A conversation is returned only if its `session_id` is the caller's session.
`GET /api/conversations/{id}/messages` therefore stops working for anyone who only knows the id.

**Development chat page:** the Next.js chat page sends the Default project's widget id and keeps the token in the
browser (local storage for now; the real widget in Phase 8 decides its own storage).

## 5. Scoping tools and knowledge (tasks 6.7, 6.8)

Tools and retrieval already take the project from the trusted context and filter by it. Phase 6 adds: the per-project
settings (cut-off, top-k, model settings) are read from the context instead of `.env` when set, and **tests that prove
it** (section 7). No tool or retrieval signature gets a project argument that the AI could fill.

## 6. Project management APIs (tasks 6.2, 6.3) - development only (D-075)

`POST /api/projects`, `GET /api/projects`, `GET /api/projects/{id}`, `PATCH /api/projects/{id}/settings`, origin and
member endpoints. All refuse unless `ENVIRONMENT=development`, and use the section 3 checks with a fake user id header
that exists only in development and tests. A script `scripts/create_demo_projects.py` creates two demo projects.
(The second demo project uses the fake store platform, since only one real Shopify dev store exists; the real second
platform comes in Phase 9.)

## 7. Tests (tasks 6.11, 6.15)

- Two projects with different stores, products, policies and documents: a visitor of one never sees the other's
  conversations, messages, tool calls, usage rows, knowledge pieces or products, through any endpoint.
- A token from project A used with project B's widget id is refused. An expired or tampered token is refused.
- An origin that is not allowed is refused; one origin cannot belong to two projects.
- A suspended project answers nothing.
- Each cell of the role table; a non-member sees "not found".
- Caches and shared state (store clients, the knowledge store, settings) are keyed by project.
- End-to-end demo: two projects through the same central agent, each answering only from its own data.

## 8. Row-Level Security spike (D-074, task 6.14)

A scratch database, RLS on `conversations` only, the project set on each connection. Report: connection handling,
effects on Alembic and the tests, speed, and failure modes. Nothing enters the repository unless the owner adopts it.
Best done AFTER migrations 0007 and 0008, so the spike tests the final table shapes.

### Spike result (run 2026-12-09; scratch database and role already dropped; nothing added to the repository or the real database)

Setup: schema copy in a scratch database, 20 projects, 40,000 conversations, a non-superuser role, `FORCE ROW LEVEL SECURITY`
and one policy on `conversations` (`project_id = current_setting('app.project_id')`, same for inserts and updates).

| Check | Result |
|---|---|
| Role without the setting | sees 0 rows (fails closed) |
| Setting = project P1 | sees only P1's 2,000 rows, even for a query with no `WHERE` |
| Insert or update that puts a row into another project | refused by the database |
| Today's database user (`chatbot`) | is a **superuser: RLS does nothing for it** (it bypasses every policy) |
| `messages` (no policy) | **still leaks**: P2's messages were readable while set to P1. Every project table would need its own policy |
| Session-level setting on a pooled connection | **survives into the next request** (next request saw P1's rows). Only a transaction-local setting (`set_config(..., true)`) is cleared at commit |
| Reading the setting without "missing is ok" | raises `invalid input syntax for type uuid: ""` once it has been reset: a crash, not a leak |
| Speed | same index plan; execution 0.25 ms without RLS, 0.60 ms with (a one-time filter is added); negligible at this size |

What adopting it would cost: (1) a second database role for the app (no superuser, no bypass) while Alembic keeps the owner
role, so two connection settings; (2) every request sets the project inside its transaction (`set_config(...,true)`), in
`get_db` and every script; (3) a policy on each of about 9 project tables, added by migrations; (4) tests currently use
the superuser, so they would need the same second role to prove anything; (5) the customer chat path knows its project from
the session, but the management endpoints serve people with several projects, so they need the project set per request too.
What it buys: a second lock if a future backend query forgets its project filter. What it does NOT cover: a bug that sets
the wrong project, and anything run as the owner role. Today the composite foreign keys, per-project filters and isolation
tests already stop cross-project reads and writes; RLS would be a safety net on top.

Recommendation: **adopt later, not now**: finish step 6 (the isolation tests and the two-project demo) first, and move to RLS
in Phase 10 together with the production database setup, where a second database role is needed anyway. The owner decides
(this gets its own D-number).

## 9. Proposed build order (each step ends with tests and the owner's review)

1. Migration 0007 + models + settings and origin handling + project APIs and demo script (6.1 to 6.4, 6.12).
2. Migration 0008 + session token + the trusted resolver replacing `get_current_project_id()` + chat page sends the
   widget id (6.5, 6.6, 6.13).
3. Per-project settings used by the agent, tools and retrieval, plus scoping tests (6.7, 6.8).
4. Memberships, roles and their tests (6.9, 6.10).
5. RLS spike and decision (6.14).
6. Isolation test extension and the two-project end-to-end demo (6.11, 6.15); update `SECURITY.md`,
   `DATABASE_DESIGN.md`, `ARCHITECTURE.md`, `PROJECT_PLAN.md`, `CHANGELOG.md`.

## 10. Open questions for the owner

- Session lifetime: 30 days of inactivity, or shorter?
- Should a suspended project show the customer a friendly "temporarily unavailable" message, or a plain error?
- Is `staff` allowed to see customer conversation text, or only usage numbers? (The table above says conversations;
  customer text may contain personal details.)
