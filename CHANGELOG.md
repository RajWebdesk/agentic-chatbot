# Changelog

Important changes to the project, newest first. Format loosely follows "Keep a Changelog".

## [Unreleased] - Phase 6: Multi-Project and Tenant Isolation (in progress)

### Added (2026-12-30; D-103, migration 0021, off by default)
- Customers can send a photo, PDF or Word file in the chat. Staff see and download it in the conversation, and it appears under requests.
- With `ATTACHMENTS_AI_READ=true` the assistant reads the file and answers about it, and asks the team only when needed (D-104). Read Google's free-key terms first.
- Turn on with `ATTACHMENTS_ENABLED=true` after applying the migration (`docs/GO_LIVE.md`).

### Added (2026-12-30; D-106, migration 0022, off by default)
- On a Shopify store, the dashboard shows which signed-in customer a chat belongs to (`docs/GO_LIVE.md` section 13).
- Signing out or switching customer on the store starts a fresh chat on that browser.

### Added (2026-12-30; D-105, no migration)
- Each conversation in the dashboard shows a visitor code, and the order numbers that visitor proved were theirs.

### Faster (2026-12-30; D-102, no migration)
- Questions about store rules need one AI call instead of two.
- The first message no longer waits for the server to wake up and a session to be made at the same time.

### Fixed and hardened (2026-12-30; D-101, no migration)
- The server no longer stalls when many requests arrive at once.
- The assistant no longer says it did something that did not happen; store errors are no longer read as "not found".
- Sizes and colours are matched however the store writes them; half-done cart changes and unchecked variants are reported honestly.
- New limits per address and per project; removing a website ends its open chats; disconnecting a store forgets its order token.
- Dashboard: unsaved typing is kept, refused saves show why, access changes ask first, better layout on phones.

### Fixed and hardened (2026-12-28; D-099, no migration)
- The assistant is told the names of the uploaded documents, so it searches them for questions that do not sound like shopping (D-100).
- The dashboard waits 70 seconds, not 15, so a sleeping free backend no longer shows "Could not reach the server"; uploads wait 5 minutes.
- Documents: titles are now found in PDF text, so each topic is searched on its own; the default match cut-off is 0.45. A long document waits for the free key's per-minute limit instead of failing. **Documents uploaded before this must be deleted and uploaded again.**
- Security: a tiny Word or PDF file can no longer exhaust the server's memory; a link can no longer hide another website behind the store's address; a price in bold is checked; a crafted chat message can no longer stall the server; card numbers written with dots are removed; a removed or demoted member's open invitations are cancelled.

### Fixed (2026-12-25; D-098, no migration)
- The assistant now knows the saved greeting, support email and website, and no longer removes the store's own link from its answers.
- Uploaded documents are searched for any question about the business; the default match cut-off is 0.55.
- The chat bubble shows the saved greeting even when the backend was asleep and answered late.

### Changed (2026-12-24; D-096 and D-097, going live on free services; no migration)
- Dashboard sign-in is now Neon Auth with Google (Clerk removed). New settings: backend `NEON_AUTH_URL`; frontend `NEON_AUTH_BASE_URL`, `NEON_AUTH_COOKIE_SECRET`. The `CLERK_*` settings are no longer read.
- Invitations are accepted only by a Google-only account with a verified address.
- Uploaded documents can be kept in a private S3-compatible bucket (`KNOWLEDGE_STORAGE=s3`, `S3_*`).
- A free AI key may serve real customers only with `ALLOW_FREE_AI_KEY_FOR_CUSTOMERS=true`.
- `CLIENT_IP_HEADER` for hosts whose edge writes the visitor's address (Render: `cf-connecting-ip`).
- Deployment: `render.yaml`, `netlify.toml`, `scripts/setup_live_database.py`, a daily clean-up workflow, `docs/GO_LIVE.md`.

### Security (2026-12-24; D-095, second round; **migration 0020**)
- A burst of messages can no longer pass the rate limit, and failed AI calls count (new table `chat_attempts`: ids and a time, no text).
- Website addresses are no longer exclusive to one project, so nobody can block the real owner.
- Per account: at most 3 projects and 5,000,000 AI tokens a day (`LIMIT_PROJECTS_PER_ACCOUNT`, `LIMIT_AI_TOKENS_PER_ACCOUNT_DAY`).
- One slow store cannot tie up every tool worker; an unconfirmed cart change is reported as unknown.
- Card numbers typed into the chat are removed. Names such as "Randi" are no longer masked; more abusive spellings are.
- Outside development the backend requires `TRUSTED_PROXY_HOPS`. `data_retention purge --every-hours` for hosts without a scheduler.
- Document search ignores pieces made with a different embedding model (upload documents again after changing AI provider).

### Security (2026-12-24; D-094, `docs/SECURITY_TEST_REPORT.md`)
- **Critical:** the development login header (`X-Dev-User-Id`) was accepted through a public tunnel. It is now off unless `ALLOW_DEV_USER_HEADER=true`, and only for direct calls from this computer.
- Oversized requests are refused; stricter price and link checks; instructions are not echoed back; no quoted helpline numbers; one return request per order; order guessing and store changes hardened.

### Fixed (2026-12-23; D-093)
- The chat bubble now shows the assistant name and greeting saved in the dashboard (`GET /api/widget-config`, allowed websites only). `data-title` and `data-greeting` on the script tag still override them.

### Changed (2026-12-22; dashboard look)
- New dashboard design (`app/dashboard/dashboard.css`): top bar, project cards, a side menu that shows one section at a time (kept in the address, for example `#store`), cards, consistent buttons and forms, usage number tiles, chat bubbles in conversations, light and dark. Rename, suspend and widget id moved to "Manage project". No backend or API change.

### Added (2026-12-22; D-091)
- Abusive words are hidden (`app/moderation.py` and the widget) and a repeat offender is paused for a few minutes. Creative spellings and many languages are covered (`app/abuse_words.json`), and the AI flags what the list misses (D-092).
- The widget shows short link labels ("Go to checkout", "View product"); stale links to the old chat cart are removed when the shopper's own cart is used.

### Changed (2026-12-21 live Shopify test; D-090)
- The assistant now uses the shopper's OWN cart on a Shopify storefront (`app/browser_cart.py`, `browser_cart` in the chat request, `cart_ops` in the response, widget `readBrowserCart` and `runCartOps`; `docs/BROWSER_CART_DESIGN.md`). Simulated store page: `demo-sites/site-a/shopify-cart-demo.html`.
- `widget.js` is no longer hidden by themes that hide empty elements (`div:empty`). The system prompt now lists cart and order abilities only when those tools are on for the project (it used to say "you cannot change the cart" always). Product details give every variant a text price and ask which variant when there are several (the response check only accepts amounts that appear as text).
- `.github/workflows/checks.yml` runs `scripts/check_all.py` on GitHub (not yet run there).

### Added (Phase 10, step 6, preparation: deployment guide)
- `docs/DEPLOYMENT.md`: host-independent guide (what runs where, database and limited-role login, secrets, settings, deploy and roll back, backups, scheduled jobs) and `backend/.env.production.example` (every production setting, names only). No provider chosen yet; nothing deployed.

### Added (Phase 10, step 5: one check command; D-089)
- `scripts/check_all.py`: runs secrets scan, frontend types and lint, backend tests, migrations-match-models, frontend build, production image (builds it and proves it refuses to start with no settings), `pip-audit` (accepted orjson advisories listed in the script) and `npm audit`. `--quick`, `--only`, `--list`; logs in `.check_logs/`. Host-independent: a CI service only has to call it.
- `app/serve.py`: the production start command now checks settings and the database role once, then becomes uvicorn. Before, a bad deployment stayed up "unhealthy" with its workers crash-looping (found by the new image check).

### Added (Phase 10, step 4: storage, retention, spend ceilings; D-088)
- File storage interface (`FileStorage`) with disk and in-memory adapters and one contract test; the start-up gate refuses production unless `KNOWLEDGE_STORAGE_IS_DURABLE=true` (a mounted volume). A cloud adapter waits for the hosting decision.
- `app/retention.py` and `scripts/data_retention.py`: clean-up of old visitor data (`RETENTION_*` settings: conversations 90 days, tool records 30, sessions 30; 0 keeps forever; open support requests and unreviewed return requests are never removed), plus `visitor-data` and `delete-project` for a merchant's data on request (shows counts first; `--yes` required; refuses the limited role).
- Migration 0019: `app_ai_usage_since(since)`, a SECURITY DEFINER function returning only total tokens and cost across all projects. AI ceilings: `LIMIT_AI_TOKENS_PER_PROJECT_DAY` (5M), `LIMIT_AI_TOKENS_TOTAL_DAY` (20M), optional `LIMIT_AI_COST_MICROS_TOTAL_DAY`; reaching one answers 429 before the AI is called and logs `ai ceiling reached`. Defaults are placeholders until the owner sets a monthly cap.
- Fixed: deleting a project failed if it had knowledge documents (no cascade); `delete_project` removes them first.

### Added (Phase 10, step 3: headers, address limits, access review; D-087)
- Security headers on every API answer (`app/security/headers.py`: nosniff, frame deny, no referrer, `no-store` on /api, HSTS outside development) and on the dashboard (`frontend/next.config.ts`; only the policy directives that cannot break sign-in).
- `app/client_address.py`: the caller's address (X-Forwarded-For only when `TRUSTED_PROXY_HOPS` says so, counted from the right) kept only as a keyed hash; IPv6 reduced to its /64.
- Migration 0018: `visitor_sessions.client_hash` and an index. New limits `LIMIT_NEW_SESSIONS_PER_ADDRESS_HOUR` (15) and `LIMIT_MESSAGES_PER_ADDRESS_DAY` (400), per project; the production gate refuses 0.
- `tests/test_endpoint_inventory.py` pins every endpoint outside the project matrix; `docs/ACCESS_REVIEW.md` is the written review.
- Dependency audit run (see docs/SECURITY.md): backend 4 advisories in orjson (transitive, unused by our code, no fix published yet; accepted and tracked), frontend 0 in production packages.
- Secrets scan of the working tree and all commits: nothing real found (three test files hold obvious fake keys).

### Added (Phase 10, step 2: Row-Level Security; D-086)
- Migration 0017: database role `chatbot_app` (no login, no superuser, cannot bypass policies, no password in the migration), helper functions, and Row-Level Security with policies on every project table, `projects`, `project_members` and `project_invites`.
- `app/rls.py`: the project, user, verified email and widget id are set per transaction (`set_config(..., true)`) at every entry point; a missing value shows no rows.
- `DATABASE_SET_ROLE` makes development and tests switch to the limited role; the start-up gate refuses a superuser, a bypass-RLS role or a switched role in production.
- `tests/test_row_level_security.py` (18 tests) runs real code paths under the limited role; a guard test fails if a table with a project loses its policy.
- Fixed: the project dashboard routes did not set the project context (found by the new tests).

### Added (Phase 10, step 1: production gate, image, logs)
- **Start-up gate** (`app/startup_checks.py`): when ENVIRONMENT is anything but "development" the backend refuses to start unless: the token key is a valid key, the session key has 32+ characters, the database password has 12+, Clerk's issuer is https, CORS lists only https sites (no localhost or `*`), the AI provider is real (Gemini only with `GEMINI_KEY_IS_PAID=true`), response checks are `enforce`, none of the cost and abuse limits is 0, logs are JSON, and no third-party tracing variable (LangSmith) is on. It also checks, at start-up, that the database role is not a superuser and does not bypass row policies (so production cannot start until Row-Level Security step 2 provides that role). Problems are named, never valued.
- **Request ids and structured logs** (`app/logging_setup.py`): every answer carries `X-Request-Id` (a caller's id is kept only if it is a plain 8-64 character token, so it cannot forge log lines); one JSON log line per request with method, route TEMPLATE, status, time, request id and project id (bound only after access was granted); never the query string, headers or bodies. `LOG_FORMAT=text|json`. The dashboard may read the id (CORS expose header).
- Outside development the interactive API pages and the schema (`/docs`, `/redoc`, `/openapi.json`) are not served. A settings error no longer prints the values it was given.
- **Production image**: `docker build --target production ./backend` (the compose file now builds the `development` target explicitly). Code inside the image, no reload, non-root user (uid 10001), read-only code, no tests or `.env` files, health check, no access log (it would include query strings). Verified by running it: refuses with no settings; with good settings it stops only on the superuser database role (as designed); started in development mode it served `/health` and `/health/db`, logged JSON without the query, reported healthy, and could not write to its code.
- 78 new tests (`test_startup_gate.py`, `test_request_logs.py`); 2018 backend tests pass, 14 skipped. No migration.

### Added (Phase 9, connection tools; D-085)
- `scripts/connect_store.py --platform shopify|bigcommerce|magento` (default shopify): `--domain` is the Shopify address, the BigCommerce store hash, or the Magento host name; each platform gets its own hidden prompt and token kind. `--from-env`, `--admin-token` and `--remove-admin-token` stay Shopify only and are refused for the others. `--status` says orders are covered by the one token on BigCommerce and Magento.
- Dashboard "Store" section: a platform choice (Shopify, BigCommerce, Magento) with the address label, example, token label and the scopes to grant for each; changing the platform clears the typed address and token. The backend already checked every address and token.
- 15 script tests added (1939 backend tests in all). Frontend tsc, eslint and next build clean. The dashboard screen is still not checked live (needs the Clerk keys).

### Added (Phase 9, step 8; D-085)
- `tests/test_cross_platform.py` (66 cases): the real tools, the order proof and the sensitive-action flow run against the mock store, Shopify, BigCommerce and Magento. Same answer shape everywhere; no customer detail in any result, even for failures; unknown order and wrong contact identical; hostile order numbers; the whole return flow (proof, eligibility, propose, confirm once, replay); no proposal without proof or across visitors; words never confirm; a changed, cancelled, vanished or unreachable order stops the action; a failing store gives a fixed answer without its own words; what a platform cannot do (orders, carts) is answered "unsupported" and changes nothing; the cart-support table is pinned.
- Fixed a time bomb: the demo orders in the mock store and the Shopify, BigCommerce and Magento fakes were dated 2026-11-20, so the 30-day return window would have made the return tests fail from 2026-12-21. They are now dated relative to now.
- 1924 backend tests pass, 14 skipped. No migration.

### Added (Phase 9, step 7; D-085)
- Magento / Adobe Commerce adapter (`app/commerce/magento/`): catalogue search, details and stock (simple products, and configurable products through their children), order and shipment lookup with the same proof rules as the other platforms. One integration token. No carts (a guest cart cannot be handed to the shopper's browser), no price sorting, no tracking links (Magento stores none).
- Address safety (`network.py`): the store address is a plain public host name only (no IP, port, path), https only. The name is resolved before EVERY request, any non-public answer (private, loopback, link-local/cloud metadata, shared, multicast, translation ranges, IPv4 wrapped in IPv6) refuses the store, and the request goes to the checked address with the name only in the Host header and TLS check, so it cannot be switched afterwards. Redirects refused. Database check as a second line.
- `PUT /api/projects/{id}/store` accepts `platform: "magento"`; factory and verifier added. Migration 0016. `tests/test_magento.py` (about 120 cases) and Magento in the shared contract suite (tracking link now optional). 1858 backend tests pass, 14 skipped.
- Not verified against a real instance: all field names; option names of configurable products are not translated. Integration role needs: Products view, Orders view, Shipments view, Store configuration read.

### Added (Phase 9, step 6; D-085)
- BigCommerce adapter (`app/commerce/bigcommerce/`): catalogue search and details, inventory, price sorting and filters, order and shipment lookup (order number plus billing email or phone, same proof rules as Shopify), and carts with a checkout link. One API account token covers all of it; the store hash lives in `store_connections.shop_domain` (checked as 3-20 lowercase letters or digits, so it can never turn into another address). Variant ids are `"<productId>:<variantId>"`. Requests go only to `api.bigcommerce.com`, redirects are refused, answers are size-capped, one retry on busy, and the store's own error words are never shown to the customer.
- `PUT /api/projects/{id}/store` accepts `platform: "bigcommerce"`; the factory builds the BigCommerce adapter; order lookup is allowed for an active BigCommerce connection (no second token).
- Migration 0015 (platform check allows `bigcommerce`; store-hash check). `tests/test_bigcommerce.py` (about 50 tests) and BigCommerce added to the shared contract suite. 1732 backend tests pass, 10 skipped.
- Not verified against a real store: all BigCommerce field names and query parameters. Needs a sandbox store (scopes: Products read-only, Orders read-only, Carts modify, Information and settings read-only).

### Added (Phase 9, step 5; D-085)
- Support escalation: tool `request_human_help` (every project, no store or proof needed) saves a support request for the team; capped at 3 per visitor per hour (`LIMIT_SUPPORT_REQUESTS_PER_SESSION_HOUR`), an identical open request is reused. The assistant is told to promise no time, outcome or channel. No email is sent.
- Dashboard: "Customer requests" section (support requests to mark handled; customer-confirmed return requests to mark reviewed, with a link to the chat) and "Assistant abilities" (two switches). Endpoints `support-requests` and `return-requests` under `/api/projects/{id}`; every member reads, every role marks (new permission `HANDLE_REQUESTS`). Only customer-confirmed return requests are listed.
- Per-project switches `enable_order_tools` and `enable_cart_tools`, OFF for every project: the chat offers those tools only when the switch is on AND the store can do it (order token present, cart-capable platform). Changes need owner or admin.
- Migration 0014 (`support_requests`, `reviewed_at`/`reviewed_by` on `pending_actions`, the two switches). `tests/test_requests.py` (21 tests) and the access and boundary matrices extended. 1661 backend tests; frontend tsc, eslint and build clean.
- Not checked live: the dashboard screens (needs the Clerk setup).

### Added (Phase 9, step 4; D-085)
- Sensitive-action framework (`app/actions.py`): the assistant PROPOSES (`request_return` stores a pending action and sends nothing); only the widget's Confirm button (`POST /api/actions/{id}/confirm`, session token required) executes. Confirm moves pending to executing in one atomic update (double click, replay and second tab act at most once), re-reads the order and re-checks eligibility, the stored order facts and the parameter fingerprint, executes, then reads the result back. Cancel and a 10-minute expiry end an action. Every step is in the row's history (audit trail). Outcome sentences are fixed backend texts, also saved into the conversation.
- First action: "return request". It only records a request for the store's team to review (no money, no store change).
- `check_return_eligibility` (`app/returns.py`): cancelled, refunded, not shipped, or past the window (default 30 days from the order date, `RETURN_WINDOW_DAYS`). Needs an order proved in this chat: a successful `lookup_order` now records that in `verified_orders` (order number only, valid 60 minutes). New `OrderAdapter.get_order(number)` for revalidation (never reachable from a tool argument).
- Widget: Confirm and Cancel buttons under a reply that proposed an action (syntax-checked; not tried in a browser yet). `/api/actions/` joins the public widget paths.
- Migration 0013: `verified_orders`, `pending_actions`. `tests/test_actions.py` (about 40 tests: owner only, replay, expiry, changed or vanished order, tampering, no confirm tool for the model). 1638 backend tests.
- Not yet: dashboard list of actions and the per-project switch (step 5).

### Added (Phase 9, step 3; D-085)
- Cart tools `get_cart` and `change_cart` (add, set quantity, remove; several changes at once), offered only when the project's store platform can hold carts. The cart belongs to the visitor session (new table `visitor_carts`, migration 0012, composite foreign key to the same project's session). The AI never sees or names a cart id: it sees numbered lines, and the backend maps numbers to the store's line ids. Results are the store's own cart after the change; the note forbids final totals and payment, and points to the store's checkout link.
- Shopify carts through the Storefront API (`commerce/shopify/carts.py`): the change is checked first (unknown or sold-out items, more than 20 of one item, unknown lines, 50 lines) and refused before the store is touched; the store's own refusal text is never repeated. `CartRefusedError`, `ErrorCode.REFUSED`.
- Tests: `tests/test_cart_tools.py` (30), the shared contract suite now runs real cart operations against a stateful Shopify fake. 1585 backend tests.
- Not yet checked against a real store: the cart queries and whether the storefront token has checkout permissions. Per-project on/off switch arrives with step 5.

### Added (Phase 9, step 2; D-085)
- Order and shipment lookup on Shopify. New `lookup_order` tool (order number + email or phone). Offered only to projects whose merchant saved a Shopify Admin token (`scripts.connect_store --admin-token`, hidden prompt, `read_orders` scope only); removing it switches the tool off. `ShopifyAdminClient` and `ShopifyOrdersAdapter` use that token for order search only (the one D-048 exception).
- Verification: exact order-number match plus constant-time contact match; unknown order and wrong contact give the same answer; the order search never contains the contact. Guess limits (`LIMIT_ORDER_*`): 5 failures / 15 attempts per visitor per hour, 100 failures per project per hour, counted from the database, which stores only a hash of the order number (`order_lookup_attempts`). Store outages are not counted.
- The contact is replaced by `[redacted]` in stored tool-run arguments, including unparseable and refused calls. Order results carry no email, phone, address or payment data.
- Migration 0011 (admin token columns, `order_lookup_attempts`). `ErrorCode.RATE_LIMITED`. `tests/test_order_lookup.py` (24 tests); contract suite now includes a Shopify-with-orders adapter. 1533 backend tests.
- Not yet checked against a real store (needs the owner's token); Shopify GraphQL field names are marked for verification.

### Added (Phase 9, step 1; D-085)
- Adapter interface for orders and carts: `OrderAdapter`, `CartReader`, `CartWriter`, helper gates `order_adapter()`, `cart_reader()`, `cart_writer()`, and `capability_problems()` which rejects inconsistent capability declarations. Normalized `Order`, `OrderLine`, `Shipment`, `Cart`, `CartLine`, `CartChange` (`app/commerce/models.py`) with no email, phone, address, name or payment fields; web-address-only links; cart changes validated before any platform is called (at most 20 of an item, 50 lines).
- `app/commerce/contact.py`: one rule for "this email or phone is on this order" (case, spaces, country codes; constant-time; too-short numbers never match).
- `app/commerce/mock_orders.py`: `MockFullAdapter`, a development and test store that supports orders, tracking and carts. No real adapter declares the new capabilities yet.
- `tests/test_commerce_contract.py`: one suite every adapter must pass (mock, full mock, Shopify now; BigCommerce and Magento later), including checks that it catches adapters that claim too much or too little.
- No migration, no download, no change to any store.

### Added (Phase 8, step 3; D-084)
- Rate limits for the public chat (`app/limits.py`, settings `LIMIT_*` in `backend/.env`): per visitor per minute (6) and per day (150), per project per day (2000), new sessions per project per hour (120). Refusal is 429 with `Retry-After`; nothing is saved for a refused message. The widget shows the message and a Retry button that waits as long as the server asked. Checked live. Ordinary tests switch the limits off (`conftest.py`); `test_rate_limits.py` (8 tests) turns them on.
- `tests/test_widget_sites.py` (10 tests): three websites through the public paths: saved records, cross-reads and writes, a widget id on the wrong site, look-alike origins, suspension. 1438 backend tests.
- The widget's cross-origin answers now expose `Retry-After` so the page can read it.

### Added (Phase 8, step 2; D-083)
- Widget: product cards (image, link, price, stock from the store, https images only), conversation restored after a page reload (only the conversation id is kept in the browser, the messages stay on the server), a "New chat" button, quiet recovery when a saved conversation no longer exists. Checked live from a separate website address.
- Dashboard: the project page shows the installation tag with a Copy button (public widget id only).

### Added (Phase 8, step 1; D-083)
- Chat widget `frontend/public/widget.js`: one script tag (`data-widget-id`, `data-api-url`, optional `data-title`, `data-color`, `data-greeting`), Shadow DOM, no libraries. Launcher and panel, typing indicator, errors with Retry, Enter to send, Esc to close, full screen on phones. Answers show links, bold and bullets as text, never HTML.
- `app/widget_cors.py`: the three public chat paths accept any website's browser calls (no credentials); the dashboard and all other paths stay closed. 9 new tests (1419 backend tests expected).
- `demo-sites/site-a/index.html`: a pretend customer website for testing the widget on its own address.
- Found and fixed in the live check: a shared regular expression made the page hang on any answer containing bold text.
- Not yet: product cards, remembering the conversation after a reload, install snippet in the dashboard, rate limits.

### Added (Phase 7, step 7; D-082)
- `tests/test_dashboard_boundaries.py` (7 tests, 1410 in total): a matrix of every project endpoint against owner, admin, staff, a stranger, a role in another project and no login; the development header is refused outside development; ids from another project do not work through this project's address; a project endpoint without a row in the matrix fails the suite. No application bug found.
- Project page: a section link bar.

### Added (Phase 7, step 6; D-082)
- Read-only views for every member: `GET /api/projects/{id}/conversations` (newest first, paged), `/conversations/{id}` (messages plus tool name, result and time; never tool arguments), `/usage?days=` (replies, tokens, tools, latency, answer checks, per day; cost only when prices are set) and `/ai-config` (the AI values in force and where each comes from; no keys or prices). A conversation of another project answers 404. Dashboard: Conversations pages, Usage and "AI settings in force" sections. 12 new tests (1403 backend tests in total).

### Added (Phase 7, step 5; D-082)
- Store connection from the dashboard: `GET/PUT/DELETE /api/projects/{id}/store` (view: any member; connect and switch off: owner or admin). The address and private token are checked against the store first and nothing is saved if it refuses; the token is sealed, never returned, logged or echoed. Same shop on two projects: 409. No encryption key: 503.
- Validation errors (422) no longer repeat the rejected input anywhere in the API, so a pasted token cannot be echoed back.
- `allowed_in_project(permission)` moved to `app/deps.py` and is shared by the knowledge and store endpoints. Store section on the project page. 22 new tests (1391 backend tests in total).

### Changed (Phase 7, step 4; D-082)
- Knowledge endpoints moved to `/api/projects/{id}/knowledge/documents` (upload, list, delete). The caller must be signed in and hold the permission in that project: staff may list, owner and admin may upload and delete; a non-member gets 404. The check runs before the file is read. The old development-only `/api/knowledge/...` endpoints and `get_current_project_id` are removed.
- Dashboard: Knowledge section on the project page (replaces the old `/knowledge` test page). To use the Default project's documents, give your user a role in it with `scripts/manage_members.py`. 1369 backend tests.

### Added (Phase 7, step 3; D-082)
- Migration 0010: `project_invites`. Owner or admin invites by email (only an owner may invite an owner); the invite is accepted automatically when the person signs in with a VERIFIED matching email (Clerk's `email_verified` claim must be true), is single use, expires after 14 days and can be cancelled. An invite never changes an existing member's role.
- Endpoints: `GET/POST /api/projects/{id}/invites`, `DELETE .../invites/{invite_id}`; the members list now includes emails.
- Dashboard: Team section (members, roles, remove, invitations). 15 new tests (1365 backend tests in total).

### Added (Phase 7, step 2)
- Dashboard pages: project list and create, project switcher (only the caller's projects), project page with settings form, allowed websites, widget id, rename, suspend and widget-id rotation (owner only). Buttons are hidden by role; the backend still checks every call. No backend change.
- Built and type-checked only: not yet used live, because the owner skipped the Clerk setup for now.

### Added (Phase 7, step 1; D-082)
- Migration 0009: `users` (Clerk user id mapped to our own id, email, last login).
- `app/auth.py`: verifies Clerk session tokens (RS256 only, issuer, expiry, allowed website); `get_current_user_id` replaces the development-only dependency; `GET /api/me`.
- The project endpoints are no longer development-only; the `X-Dev-User-Id` header is honoured in development only.
- Frontend: `@clerk/nextjs`, sign-in and sign-up pages, protected `/dashboard` with a "who am I" check (`src/proxy.ts`).
- Dependency: `PyJWT` (backend), `@clerk/nextjs` (frontend). Dockerfile: longer uv download timeout (the network was slow). 16 new tests (1350 backend tests in total).

### Added (Phase 6, steps 5 and 6)
- Row-Level Security spiked in a scratch database (dropped afterwards; nothing in the repository); decision D-081: adopt in Phase 10.
- `tests/test_tenant_isolation.py`: database shape, chat records, store connections and tokens, no shared caches (9 tests; 1334 in total).
- Still to do: the live two-project demo (needs the owner's second Shopify dev store).

### Added (Phase 6, step 4; D-080)
- `app/access.py`: the permission table (owner, admin, staff) and `authorize()`; a non-member gets 404, a member without the permission gets 403.
- `app/members.py`: add, change and remove members; an admin cannot touch owners; the last owner cannot be removed or demoted.
- Project endpoints now check the caller's role on every call; development-only `X-Dev-User-Id` header stands in for login (Phase 7). New: member endpoints and `POST /api/projects/{id}/widget-id/rotate` (owner). The creator becomes owner; the list shows only the caller's projects with `my_role`.
- `scripts/manage_members.py` (give a development user a role) and `--owner` on `create_demo_projects`. No migration. 19 new tests (1325 backend tests in total).

### Added (Phase 6, step 3; D-079)
- `app/project_context.py`: the project context (names, notes, model and knowledge settings, platform) built from the resolved session.
- The system prompt uses the project's business and assistant name, and appends the owner's fenced notes after all platform rules.
- Per-project temperature and top_p (`with_project_sampling`, a copy of the AI service) and per-project knowledge limit and cut-off (`min_similarity` on every knowledge base, `knowledge_limit` and `knowledge_min_similarity` in `ToolContext`).
- Every active project may use all five tools. 28 new tests (1306 backend tests in total).

### Added (Phase 6, step 2; D-078)
- Migration 0008: `visitor_sessions` and `conversations.session_id`.
- `POST /api/session`, signed session tokens (`app/sessions.py`), the trusted resolver `get_chat_session`; chat endpoints now need `X-Session-Token`, and conversations are private to their session.
- `SESSION_SIGNING_KEY` and `SESSION_LIFETIME_DAYS` settings, `scripts/make_session_key.py`.
- Chat page: starts a session and sends the token (`NEXT_PUBLIC_WIDGET_ID`).
- Roughly 68 new tests (1278 backend tests in total).

### Added (Phase 6, step 1; D-073 to D-077)
- `docs/PHASE6_DESIGN.md`: the Phase 6 design (database changes, roles, trusted resolver, tests, build order).
- Migration 0007: widget id, status and `updated_at` on `projects`; tables `project_settings`, `project_origins` and `project_members`.
- Project management API (development-only): create, list, read, rename or suspend, settings, allowed websites (`/api/projects`).
- `app/projects.py`, `app/project_schemas.py`, `require_development` in `app/deps.py`, and `scripts/create_demo_projects.py`.
- 73 new tests (1210 backend tests in total).

## [Earlier] - Phase 3: Central AI Agent and Tool System

### Added
- Common store shapes and a `CommerceAdapter` contract (`backend/app/commerce/`), a mock store with a 13-product rupee catalogue (sizes, colours, out-of-stock variants, a sold-out product, deliberate prompt-injection test text), and a per-project adapter lookup that refuses projects with no store.
- Tool argument and result shapes (`backend/app/tools/schemas.py`) for `search_products`, `get_product_details`, `check_inventory` and `search_knowledge`, with input limits and no way for the AI to name a project.
- Shared input check `app/validators.py` (NUL characters).
- 84 new tests (150 backend tests in total).

### Added (Phase 3, Step B)
- Tool registry, executor (permission, JSON, schema, time-limit and result-size gates, safe coded errors), per-project tool permissions that fail closed, and the trusted `ToolContext` (`backend/app/tools/`).
- The four tools: `search_products`, `get_product_details`, `check_inventory` (understands size words such as "medium") and `search_knowledge`, plus their AI-facing descriptions.
- Mock knowledge base (`backend/app/knowledge/`) with six invented store policies and a per-project lookup that never shares documents between projects.
- Tool settings: `TOOL_TIMEOUT_SECONDS`, `TOOL_MAX_ARGUMENTS_CHARS`, `TOOL_MAX_RESULT_CHARS`.
- 89 new tests (239 backend tests in total).

### Added (Phase 3, Step C)
- Tool-calling support in the AI layer: messages that carry tool requests or tool results, `ModelResponse` (text and/or tool requests, token usage, cut-off flag), `AIService.generate(messages, tools)`, and the OpenAI mapping for all of it.
- `ScriptedAIService`: a scripted fake AI for testing the agent loop without a key.
- 23 new tests (262 backend tests in total).

### Added (Phase 3, Step D)
- The agent loop (`backend/app/agent/loop.py`) built with LangGraph: ask the AI, run requested tools through the safe executor, feed back the results, repeat, with limits on rounds and tools per round, a forced final answer (or fixed fallback message) when the limit is hit, and AI failures passed up unchanged.
- Settings `AGENT_MAX_TOOL_ROUNDS` and `AGENT_MAX_CALLS_PER_ROUND`.
- 25 new tests (287 backend tests in total).

### Added (Phase 3, Step E)
- The agent's real instructions (`backend/app/agent/prompts.py`) with a safe store-name placeholder.
- Migration `0003` and the `ToolCall` model: an audit trail of tool use, protected by a composite foreign key so a tool call can never belong to another project's conversation.
- `/api/chat` now runs the agent loop and saves tool records with the reply; the response shape and history endpoint are unchanged and hide tool details.
- The app's own log lines are shown in the server console.
- 42 new tests (327 backend tests in total).

### Changed
- The AI now always receives the agent's instructions as the first message of each chat request.

### Added (Gemini support)
- `AI_PROVIDER=gemini` through Google's OpenAI-compatible endpoint, with `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_KEY_IS_PAID` and `AI_REASONING_EFFORT` settings, a fixed Google address, and a guard that refuses free-tier keys outside development (D-045).
- Tool requests from providers that omit or repeat call ids now get unique ids instead of being dropped.
- Provider error logs now include the status, error code and offending parameter name (never the provider's message).
- 18 new tests (345 backend tests in total).

### Added (real-AI setup safety)
- `tests/conftest.py` forces the fake AI and blank keys for every test run, so your real `.env` can never make tests call a real (paid or privacy-sensitive) service.
- `backend/scripts/check_ai.py` (`uv run python -m scripts.check_ai`): prints the settings in use (never the key), sends one harmless test message, and checks that the AI can ask for a tool without running it.
- A blank setting line such as `AI_REASONING_EFFORT=` in `.env` now means "not set".
- 6 new tests (351 backend tests in total).

### Verified with a real model (Gemini)
- The first real AI calls worked end to end through the chat endpoint (search, stock, policy, Hinglish, out-of-scope, injection test).
- Tool requests now carry provider data (Gemini 3 "thought signatures") that is sent back unchanged; without it Gemini rejects the next step.
- `scripts/check_ai.py` gained a full round-trip check.
- Tests no longer assume an empty development database, and provider log messages are provider-neutral.
- 355 backend tests in total.

### Added (Phase 3 evaluation)
- The evaluation set (`backend/evals/`): 37 invented customer messages across ten categories, automatic checks (every price and link must come from tool results; tool use; required and forbidden wording; language match), and a runner that writes reports. 37 of 37 cases pass on Gemini after two rounds of fixes (D-047).
- Prompt rule: answer in the language of the customer's latest message and never switch.
- 39 new tests (394 backend tests in total).

### Added (Phase 4: store token storage)
- Migration `0004`: `store_connections` table with database rules (shop address format, one store per project, one project per shop).
- Token encryption (`backend/app/security/crypto.py`, Fernet) that binds each sealed token to its project, platform and shop.
- Saving and loading store connections (`backend/app/stores/connections.py`) with strict address and token checks.
- Scripts `make_encryption_key` and `connect_store`; setting `TOKEN_ENCRYPTION_KEY`.
- Library `cryptography`.
- 82 new tests (476 backend tests in total).

### Added (Phase 4: Shopify client and adapter)
- Shopify Storefront client, mapping and adapter (`backend/app/commerce/shopify/`) with strict address, redirect, timeout, size and retry rules; the commerce factory now prefers a project's connected store and uses the fake store only in development.
- `scripts/check_store.py` to check a connected store with read-only queries.
- Settings `SHOPIFY_API_VERSION`, `EXPOSE_EXACT_STOCK`, `COMMERCE_USE_REAL_STORE` and Shopify timeouts; `httpx2` is now a declared dependency.
- 145 new tests (621 backend tests in total), all on a fake Shopify.

### Changed
- The tools show at most 40 variants of a product and say when more exist; product ids in tool descriptions are store-neutral; the tool result size limit is 16,000 characters.

### Verified live (Shopify dev store)
- The dev store is connected and checked: shop, products, details and stock levels all work, and an end-to-end run with Gemini answered four questions correctly from real store data (D-053).
- `scripts.connect_store --from-env` reads the shop address and token from `backend/.env` (a pasted `https://.../` address is cleaned).
- `evals.run_eval --store mock|real`.
- Tests no longer depend on the development database holding no store connection (636 backend tests in total).

### Added and fixed (task 4.11: integration tests and the real-store evaluation)
- 16 end-to-end offline tests with store failures; a 24-case real-store evaluation (`evals/cases_real.py`); `--store`, `--repeat` options for the evaluation runner.
- Search can sort by price (`sort`) and reports `more_available`, so "cheapest" questions are answered from price-sorted results and truncated lists are not presented as complete.
- Invented policy documents are no longer served to a real store or outside development.
- Prompt: language rule taught by example in both directions; do the part you can of a mixed request; never mention internal field names; sort by price for "cheapest".
- In the fake store a category is a soft keyword (as on Shopify).
- `connect_store --erase-from-env` removes the plain-text token line after saving it encrypted.
- 692 backend tests in total.

### Changed / Added (Phase 4: live store, evaluation checker, housekeeping)
- Connected a new Shopify development store (`sneak-vt2kztpt`) after the first one's private token was rejected for reasons inside Shopify (D-055). `check_store` passes and the chat lists real products with working links.
- Evaluation checker (`backend/evals/checks.py`): dollar amounts (`$`, `USD`) are recognised as prices, and a new FAIL check `grounded_currency` catches a correct number shown in the wrong currency. 9 new harness tests (D-056).
- `evals/cases_real.py` header now describes the new store and the currency caveat.
- Chat page banner (`frontend/src/app/chat/ChatWindow.tsx`) no longer says the assistant cannot look up products.
- `.claude/launch.json` lets the app start the backend and frontend as preview servers.
- Known: the free Gemini key's daily quota (500 requests for `gemini-3.5-flash-lite`, 20 for `gemini-3.5-flash`) stopped the live real-store evaluation at case 32 of 72; task 4.11 stays open until the rest is run (D-056).

### Added (Phase 5: knowledge base and RAG)
- Document pipeline (`backend/app/knowledge/`): `documents.py` (checks an upload, reads TXT, PDF via `pypdf`, DOCX via the standard library, cleans the text), `chunking.py` (heading-aware pieces with overlap), `embeddings.py` (Gemini or OpenAI embeddings of 768 numbers, plus a fake for tests), `storage.py` (original files, path-safe), `service.py` (all-or-nothing ingest, list, delete), `pgvector_kb.py` (project-scoped meaning search with source labels).
- Migration `0005`: tables `knowledge_documents` and `knowledge_chunks` (`vector(768)`), with a composite foreign key that keeps every piece in its document's project. `app/db_types.py` adds the vector column type.
- API `POST/GET/DELETE /api/knowledge/documents` (development-only for now) and the page `/knowledge` to upload, list and delete documents; a link from the status page.
- A project with uploaded documents is now answered from them (`knowledge/factory.py`).
- New settings `KNOWLEDGE_*` (limits, chunk size, embedding model, similarity cut-off 0.60, storage folder, `KNOWLEDGE_USE_UPLOADED_DOCUMENTS`).
- New dependency: `pypdf` 7.2.0. 149 new tests (850 backend tests in total).
- Fixed along the way: Hindi file names, `limit=0`, and Gemini embeddings responses with a missing index (D-057).
- Usage records (plan 3.15, D-072): migration 0006 applied (table `usage_records`); every reply saves its AI requests, tokens, tools, latency, response-check outcome and, when `AI_INPUT_PRICE_PER_MILLION_TOKENS` and `AI_OUTPUT_PRICE_PER_MILLION_TOKENS` are set, an estimated cost; per-project totals in `app/usage.py`. 32 new tests (1137 backend tests in total).
- Small V2 items (plan 3.12, 3.13, 3.14, 4.12, 6.16; D-068 to D-071): runtime response checks on every answer (`app/agent/grounding.py`, `RESPONSE_CHECKS`), commerce capability flags and the `unsupported` tool error, the `compare_products` tool, structured replies with product cards (`app/agent/reply_info.py`, `reply` field on messages, cards in the chat page), and the new documents `docs/SECURITY.md` and `docs/DATABASE_DESIGN.md`. 157 new tests (1105 backend tests in total). Draft migration 0006 (usage records, plan 3.15) is written but NOT applied.
- Model settings (D-067, plan 2.11): optional `AI_TEMPERATURE` and `AI_TOP_P`, sent only when set and only to models that accept them (`app/ai/model_settings.py`); `check_ai` and evaluation reports print the sampling settings. Conversation history is also cut to `CHAT_HISTORY_MAX_CHARS` characters, newest first (`app/agent/history.py`, plan 2.12). 48 new tests (948 backend tests in total).
- The backend now runs in Docker on Linux (D-066) because Windows Smart App Control blocked an unsigned compiled package: new `backend/Dockerfile`, `backend/.dockerignore` and a `backend` service in `docker-compose.yml` (profile `app`). All 900 backend tests pass inside the container. The storage key check now behaves the same on Linux and Windows (8 new test cases).
- Tool interface decided (D-065): all four tools use direct tool calling, none uses MCP, and tool definitions stay MCP-shaped. New section "Tool interface" in `ARCHITECTURE.md` and `tests/test_tool_mcp_shape.py` (31 tests, 892 backend tests in total).
- Scope V2 and Project Plan V2 adopted as the baseline (D-060): `PROJECT_SCOPE.md` replaced, `PROJECT_PLAN.md` aligned (20 new unticked V2 tasks, nothing completed was changed, stale tracker fixed), D-005 resolved, open questions D-061 to D-064 added, and `docs/SCOPE_V2_GAP_ANALYSIS.md` written.
- Live evaluation on the real store (24 cases, then 48 more): two prompt fixes (gift cards and similar items are products; say 'I cannot look up orders yet' in the first sentence) and the evaluation runner now ignores uploaded documents so results never depend on the development database (D-059). Phases 4 and 5 closed (4.3 deferred to Phase 7).
- Unexpected server crashes now answer with a generic JSON 500 that carries CORS headers (`CatchAllErrorsMiddleware`, D-058), so the chat and knowledge pages show "Something went wrong on our side" instead of "could not reach the server". 11 new tests (861 backend tests in total).
- Chat page: assistant messages now show clickable links, bold text and bullets instead of raw Markdown (`frontend/src/lib/richText.ts`, `chat/RichText.tsx`); only http and https links are clickable, and nothing is ever drawn as HTML.
- Similarity cut-off measured live on a realistic policy (right section first for 20 of 20 questions) and kept at 0.60 (D-057).

## [Phase 2 complete] - 2026-12-01 - Basic AI Chatbot (real OpenAI key and model deferred, D-035)

### Added
- AI service layer in `backend/app/ai/`: interface, fake AI (default), OpenAI service, factory, error types, temporary basic prompt.
- AI settings (`AI_PROVIDER`, `OPENAI_API_KEY`, `OPENAI_MODEL`, timeout, max output tokens); the key is a hidden secret value.
- Tests for the AI layer using a fake AI and a fake network.
- Migration `0002`: `projects`, `conversations` and `messages` tables, a built-in Default project, and database rules that stop a message from belonging to a different project than its conversation.
- Database tests for the chat tables and isolation rules.
- Chat API: `POST /api/chat` and `GET /api/conversations/{id}/messages`, with message length and history limits, safe AI error answers, and project-scoped queries (66 backend tests in total, including edge cases: Unicode, line breaks, HTML kept as text, instruction-style messages, NUL characters).
- Chat page at `/chat` (message list, input, loading and error states, Retry and Edit for unsent messages, conversation restored after reload, responsive layout), and a link to it from the home page.

### Fixed
- A message containing the NUL character no longer causes a server error after an AI call; it is refused with a 422 first.

### Changed
- CORS now allows `POST` (and the `Content-Type` header) from the frontend origin.

## [Phase 1 complete] - 2026-12-01 - Project Foundation

### Added
- Repository structure (`backend/`, `frontend/`, `docs/`), `.gitignore` and README.
- Project documentation: `PROJECT_SCOPE.md`, `PROJECT_PLAN.md`, `DECISIONS.md`, `ARCHITECTURE.md`, `TECH_STACK.md`, `DEVELOPMENT_GUIDE.md`.
- Backend: FastAPI app on Python 3.12 managed with uv; settings from `.env`; `/health`, `/health/db` and a development-only `/dev/db-test` endpoint.
- Database: PostgreSQL 16 with pgvector in Docker (`docker-compose.yml`); SQLAlchemy connection; Alembic migrations; migration `0001` (pgvector extension and temporary `connection_test` table).
- Backend tests (pytest): health checks, database write and read, CORS, development-only endpoint.
- Frontend: Next.js 16 with TypeScript; status page showing backend and database health.

### Notes
- Database connections time out after 5 seconds; `/health/db` returns a generic 503 on failure.
- The starter template's Google Fonts import was removed (system fonts used).
