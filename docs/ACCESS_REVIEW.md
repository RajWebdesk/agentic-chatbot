# Access review (Phase 10, step 3; plan task 10.9)

Who may call every endpoint, and which test fails if that changes. Reviewed 2026-12-18 against the code at migration 0018.

Two tests pin the whole list, so nobody can add an endpoint without deciding who may call it:
`tests/test_dashboard_boundaries.py` (every `/api/projects/{project_id}/...` endpoint, per role, plus "no id crosses a project")
and `tests/test_endpoint_inventory.py` (everything else).

## Outside a project

| Endpoint | Who may call | How it is enforced |
|---|---|---|
| `POST /api/session` | A website that is on a project's allowed list, with that project's widget id | `app/sessions.py`: unknown widget id, unlisted website and missing Origin all get the same 403; suspended project 403; limits per project and per network address (429) |
| `GET /api/widget-config` | The same as `POST /api/session` | Returns only the assistant name and greeting; no session is created; unknown widget id, unlisted website, missing Origin and a suspended project get 403 |
| `POST /api/chat`, `GET /api/conversations/{id}/messages`, `POST /api/actions/{id}/confirm`, `/cancel` | The holder of a signed visitor session token | `get_chat_session`: the project and session come from the signed token, never from the request; the conversation must belong to that session; limits per session, project and address |
| `POST /api/attachments` | The holder of a signed visitor session token; 404 unless `ATTACHMENTS_ENABLED` is on | Same session rules as chat; a conversation id must belong to that session; type decided from the bytes (JPEG, PNG, WEBP, PDF, DOCX); 5 MB; limits per session, per project and on total space. With `ATTACHMENTS_AI_READ` the file goes to the AI provider; what it says is treated as data |
| `GET /api/shopify/proxy/{widget_id}/identity` | Shopify, for that project's store; 404 unless `SHOPIFY_IDENTITY_ENABLED` is on | HMAC with the store app's client secret over the whole address, no repeated parameter, at most 5 minutes old, shop must be the connected one; one 403 for every reason. Returns only a two-minute proof |
| `POST /api/identity` | The holder of a signed visitor session token, with that proof; 404 unless switched on | Proof signed by this backend, same project as the session, not expired; a session already linked to another customer is refused (409) |
| `GET /api/me`, `GET /api/projects`, `POST /api/projects` | Any signed-in dashboard user (their own data only) | `get_current_user_id` (Neon Auth token verified by the backend); the list shows only the caller's projects |
| `GET /health`, `GET /health/db` | Anyone | Return no secrets and no data (tested) |
| `POST /dev/db-test` | Development only | 404 outside development (tested) |
| `/docs`, `/redoc`, `/openapi.json` | Development only | Not served outside development (start-up wiring, tested) |

## Inside a project (`/api/projects/{project_id}/...`)

Not a member: 404 (same as a missing project). A member without the permission: 403. Roles: owner everything; admin everything
except suspend and widget-id rotation; staff view and handle requests. The full per-endpoint table is `EXPECTED` in
`tests/test_dashboard_boundaries.py` and is checked against the application's own route list.

`GET /api/projects/{project_id}/attachments/{attachment_id}` (a file a customer sent) needs `view_project`, so **staff can download customers' files**. It is always sent as a download, never shown as a page. No virus scan.

## Layers behind these checks

1. The backend decides the project (token or permission check), never the caller.
2. Per-project filters and composite foreign keys (a row cannot point at another project's row).
3. Row-Level Security under the limited database role (D-086): the database itself hides other projects' rows.
4. Security headers on every answer (`app/security/headers.py`; dashboard headers in `frontend/next.config.ts`).

## Open items

- Sign-in claims and the invitation email check (Neon Auth, D-097) have only been tested with throwaway tokens and a stand-in
  account table. Re-review with the real Neon project (`GO_LIVE.md` step 9).
- Whether `staff` may read conversation text is still an owner decision (open since D-080).
- Per-address limits only work when `TRUSTED_PROXY_HOPS` matches the real number of proxies in front of the backend.
