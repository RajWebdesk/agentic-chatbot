# Changelog

Important changes to the project, newest first. Format loosely follows "Keep a Changelog".

## [Unreleased] - Phase 6: Multi-Project and Tenant Isolation (in progress)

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
