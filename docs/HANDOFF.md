# Handoff - Central AI Commerce Assistant Platform

Snapshot taken **2026-12-03, evening** (about 19:45 IST). Rewritten from scratch after the Scope V2 work. Read this
first, then `PROJECT_SCOPE.md` (Scope V2, the baseline) and `PROJECT_PLAN.md` (tasks and progress), then `DECISIONS.md`
(every decision and its reason, D-001 to D-072). Nothing in this file is a secret: no keys, tokens or passwords appear here.

## 0. LATEST SNAPSHOT (2026-12-21) - read this first; sections below are older history

**State of the project.** Phases 1 to 9 are built. Phase 10 (production readiness) steps 1 to 4 are built, step 5 is partly built, steps 6 to 11 are blocked on owner decisions. Alembic head is **0019**. Backend suite: **2131 passed, 14 skipped**. `python scripts/check_all.py` runs every check (9 checks, all passing at the last full run).

**Git.** Phases 7 to 10 are committed (`26bab93` is the latest). Uncommitted today (6 small files, all from the 2026-12-21 session): `backend/app/agent/prompts.py` (identity rule), `backend/tests/conftest.py`, `test_agent_prompt.py`, `test_startup_gate.py`, `frontend/src/app/dashboard/projects/[id]/ProjectPanel.tsx` (messages shown under the section used), `frontend/src/lib/chatApi.ts` (saved chat session keyed by widget id). The owner commits and pushes. A GitHub repository exists (`RajWebdesk/agentic-chatbot`), so a CI file for GitHub Actions that calls `scripts/check_all.py` could be written (not asked for yet).

**Phase 10 done (decisions D-086 to D-089, details in CHANGELOG and sections 11h below):**
1. Start-up safety gate (`app/startup_checks.py`), production image, JSON logs and request ids, `python -m app.serve` (exits 1 on unsafe settings).
2. Row-Level Security: migration 0017, role `chatbot_app` (NOLOGIN, no password), `app/rls.py`, 18 tests under the role.
3. Security headers (API and dashboard), per-address limits from a keyed hash (migration 0018, `TRUSTED_PROXY_HOPS`), `docs/ACCESS_REVIEW.md`, endpoint inventory test, secrets scan clean, dependency audit (4 orjson advisories accepted: transitive, unused, no fix published).
4. File-storage interface, retention clean-up and merchant data deletion (`scripts/data_retention.py`, owner login only), AI spend ceilings (migration 0019, function `app_ai_usage_since`).
5. `scripts/check_all.py`. 6 (preparation only): `docs/DEPLOYMENT.md`, `backend/.env.production.example`.

**Blocked on the owner (see `docs/PHASE10_DESIGN.md` section 6):** hosting and region, domain, secrets store, staging, monitoring vendor, paid Gemini key and monthly spend cap, retention periods and privacy review, first merchant, support contact. Also: Shopify Admin `read_orders` token plus a test order, BigCommerce sandbox, Magento test instance (all order and cart code is tested against fakes only), a second Shopify dev store (task 6.15), and `widget.js` never checked in a real browser beyond the earlier demo.

**Local development setup right now (all in git-ignored files, no secrets here):**
- Clerk is connected (dev instance): keys in `frontend/.env.local`, `CLERK_ISSUER` and `CLERK_AUTHORIZED_PARTIES` in `backend/.env`. The owner signed in; `/api/me`, project list, members and invites returned 200. **Still to do in Clerk:** add the `email` and `email_verified` claims under Sessions, Customize session token (without them invites are not accepted; sign-in works). Clerk warns that `createRouteMatcher` in `frontend/src/proxy.ts` is deprecated (works; migrate later).
- `backend/.env` ends with `DATABASE_SET_ROLE=chatbot_app`: the development backend runs as the limited role so Row-Level Security applies live. Remove that line and restart the backend to return to the owner login. The tests ignore it (conftest blanks it).
- `AI_PROVIDER=gemini` with a FREE key: test data only (D-045).
- `backend/.env` contains stray pasted text (an old chat log) that causes harmless python-dotenv warnings; the owner can delete those lines.
- The development Docker image was rebuilt on 2026-12-21 (it was missing PyJWT); no more per-run pip installs needed.
- Projects in the dev database: "Default project" (no members) and "Sopify" (owner: the signed-in user; business name "Skate", chatbot name "Morph"). The Default project's allowed website and Shopify connection (`sneak-vt2kztpt.myshopify.com`) were removed on 2026-12-21 at the owner's request so Sopify can use them (a website address and a shop can belong to only one project). **Next for the owner:** add `http://localhost:3000` under Sopify's allowed websites, connect the store in Sopify's dashboard (Storefront token), reload `/chat`.
- Leftovers on the owner's machine: a stuck container `loving_mcnulty` (`docker stop loving_mcnulty`) and image `chatbot-backend-prod:test` (`docker rmi chatbot-backend-prod:test`).

**Findings from the 2026-12-21 live session (so nobody repeats the debugging):**
- `/chat` is tied to ONE project through `NEXT_PUBLIC_WIDGET_ID` in `frontend/.env.local`, and the page saved its visitor session in the browser (`localStorage`), so a changed widget id was ignored for up to 30 days. Fixed: the saved session key now includes the widget id.
- The dashboard showed action results (saved, errors such as "website already used by another project", 409) at the top of the page, far from the form. Fixed: messages show under the section's heading.
- The assistant sometimes searched the knowledge base for its own name instead of answering. Fixed with a prompt rule ("who you are is given above, answer without a tool"); verified live 4 of 4. The AI is still not deterministic.
- The browser error "Failed to connect to MetaMask" in the Next.js overlay comes from the owner's MetaMask Chrome extension, not from this code.
- `.claude/launch.json` starts the frontend preview (`frontend`) and the backend (`backend`); the preview server has stopped on its own several times (restart it with `preview_start`).

**Update (2026-12-21, later):** the six files are committed (`dcc1854`). `.github/workflows/checks.yml` written (runs `scripts/check_all.py` on push to main and on pull requests; throwaway database password, no secrets). NOT yet run on GitHub: it takes effect after the owner commits and pushes, and the first run may need small fixes (for example, whether the backend starts without `backend/.env`).

**Update (2026-12-21, live Shopify storefront test):** (a) `widget.js` was hidden by the theme's `div:empty{display:none}`; fixed with an inline `display:block !important` on the host. (b) The system prompt still said "you cannot change anything (cart ...)" even with cart tools on, so the AI never called them; `build_system_prompt` now takes `carts` and `orders` flags (wired in `routers/chat.py`), tests added. Verified live: `get_cart` is called and answers from the tool. **Shopper's own cart built (D-090, `docs/BROWSER_CART_DESIGN.md`):** on a Shopify storefront the widget reads `/cart.js`, sends a snapshot (`browser_cart`), and runs the `cart_ops` the cart tools queue against `/cart/add.js` and `/cart/change.js`; the old separate chat cart remains only as a fallback (non-Shopify store or no snapshot). Verified: 2159 backend tests pass; live on the simulated store page (`demo-sites/site-a/shopify-cart-demo.html`: asked which variant, add, read a cart the chat never made, remove, store refusal shown as an error box) with the real AI and the real store catalogue. **NOT yet checked on the real Shopify theme preview**: reload with Ctrl+Shift+R and try add, view cart, remove; real themes may not refresh the cart icon until the cart drawer opens or the page reloads. The widget needs the tunnel addresses again if they changed. Earlier fixes the same day: widget hidden by `div:empty` (fixed), prompt hard-coded "cannot change cart" (fixed), variant text prices (fixed, `check_inventory` still has only `price_minor`), Shopify timeouts raised in `backend/.env` (connect 10 s, read 15 s). Test visitors must use origin `https://sneak-vt2kztpt.myshopify.com` (`http://localhost:5500` was added and removed again for the simulated page test; add it again to reuse that page).

**2026-12-22:** the owner confirmed the browser cart works on the real theme (tool results in the database are the browser kind). Built D-091 (abuse masking and pause, short link labels, old chat-cart links removed); 2173 tests pass; checked on the simulated store page. Not yet checked on the real theme. The earlier browser-cart work is committed (`60b8343`); D-091 is not committed yet.

**2026-12-22 (later):** D-092: wider abuse filter (`app/abuse_words.json`, AI `[[ABUSE]]` marker). After editing the list run `python scripts/sync_abuse_words.py`. Not checked on the real theme.

**Next, in order:** (1) owner finishes Sopify setup and tests chat and settings live; (2) the two Clerk claims, then test an invite; (3) owner answers the hosting and AI-key questions so steps 6 to 11 can proceed; (4) optional GitHub CI file; (5) commit the six files.

## 1. What this is

One central AI shopping and support assistant that many online stores can use, with each store's data kept strictly
separate. Stack: Next.js + React + TypeScript (frontend), Python + FastAPI (backend, running in Docker on Linux),
PostgreSQL 16 + pgvector (Docker), OpenAI-compatible AI (Gemini now, OpenAI later), a LangGraph agent loop with
backend-enforced tools, Shopify as the first store platform.
The owner is **learning**: explain in simple language, work in small steps, and discuss decisions before making them
(section 10).

## 2. Where things stand

| Item | State |
|---|---|
| Repository | `https://github.com/RajWebdesk/agentic-chatbot` (private). Last commit `cb56f29`. **49 files are uncommitted** (32 changed, 17 new): the Scope V2 small items, the usage records, new tests and the new docs. The owner commits and pushes |
| Phases 1 to 5 | **Done** (foundation, basic chatbot, agent and tools, Shopify, knowledge base and RAG). 4.3 (the merchant "Install app" flow) is deferred to Phase 7 (D-049) |
| Scope V2 | **Adopted as the baseline** (D-060). `SCOPE_V2_GAP_ANALYSIS.md`: of 55 requirements 28 built, 12 partial, 5 missing (all in or before Phase 6, plus our own rate limits), 10 belong to later phases |
| V2 small items | **All done except 5.13** (the local-versus-API embedding evaluation, waiting for the owner's approval of downloads) |
| Phase 6 | **In progress (2026-12-07).** Design agreed (`PHASE6_DESIGN.md`, D-073 to D-076). **Step 1 built** (D-077): migration **0007** (widget id, settings, allowed websites, members), development-only project API, demo-project script (not yet run). **Step 2 built** (D-078): migration **0008**, visitor sessions, `POST /api/session`, trusted resolver; **chat endpoints now need a session token** (the chat page does this itself; `NEXT_PUBLIC_WIDGET_ID` is in `frontend/.env.local`, `SESSION_SIGNING_KEY` in `backend/.env`, both Git-ignored; back them up with the other settings). **Step 3 built** (D-079, no migration): a project's names, store notes, temperature, top_p and knowledge limit and cut-off are used for that project only (`app/project_context.py`); every active project may use all five tools. **Step 4 built** (D-080, no migration): roles owner/admin/staff checked on every project endpoint (404 for non-members, 403 for missing permission), member endpoints, widget-id rotation, development-only `X-Dev-User-Id` header as the login stand-in; `scripts/manage_members.py` gives a dev user a role (the Default project has NO members yet). **Phase 9 step 1 built (adapter interface for orders and carts, contact matching, `MockFullAdapter`, shared contract suite; no migration; nothing user-visible). Next: step 2, Shopify order and shipment lookup with customer verification (needs the owner's Shopify order credential).** **Phase 9 design agreed (`PHASE9_DESIGN.md`, D-085: all seven recommendations accepted; nothing built; step 1 = adapter interface and contract tests).** **Phase 8 step 3 built (rate limits D-084, three-website isolation tests, error handling; 1438 tests).** **Phase 8 steps 1 and 2 built (D-083): `frontend/public/widget.js`, `app/widget_cors.py`, `demo-sites/site-a`; cards, restore, install snippet; 1419 tests; checked live on a separate origin, the dashboard snippet not yet (Clerk).** **Phase 7 step 7 built (permission and boundary matrix tests, section links; 1410 tests; Phase 7 is code-complete but NOT checked live: needs the Clerk keys).** **Phase 7 step 6 built (read-only conversations, usage and AI settings views; `routers/insights.py`; 1403 tests; staff may read conversations, decided).** **Phase 7 step 5 built (store connection from the dashboard; 1391 tests; 422 answers no longer echo input).** **Phase 7 step 4 built (knowledge API per project and permission-checked; Knowledge section in the dashboard; old `/api/knowledge` and `/knowledge` removed; 1369 tests).** **Phase 7 step 3 built (team and invites; migration 0010; 1365 tests; the session token needs an `email_verified` claim in Clerk, see PHASE7_DESIGN.md).** **Phase 7 step 2 built (project list, create, switcher, settings page; not yet checked live: the owner skipped the Clerk setup).** **Phase 7 step 1 built (2026-12-11, D-082; Clerk): migration 0009 applied, `app/auth.py`, `/api/me`, sign-in pages, protected `/dashboard`; 1350 backend tests; waiting for the owner to create the Clerk app and add keys (see PHASE7_DESIGN.md).** Earlier: **Step 5 done** (RLS spike; D-081: adopt in Phase 10). **Step 6 mostly done** (isolation tests extended, docs updated, **1334 tests pass**); what is left of Phase 6 is the LIVE two-project demo (6.15): the owner creates a second Shopify dev store and connects it to "Demo Shop Two" with `connect_store --project-id` (token at a hidden prompt); then run `create_demo_projects --owner <uuid>`, add each project's website with the API, and chat as both. Old note: step 6 was (RLS spike) and step 6 (isolation tests and the two-project demo; the demo needs a second catalogue for the demo projects). Open: whether `staff` may read conversation text (step 4) |
| Phases 7 to 10 | Not started |
| Tests | **1334 backend tests pass inside Docker** (`docker compose run --rm backend python -m pytest -q`); frontend lint and type check clean |
| Backend runtime | A Linux container (`docker compose up backend`, D-066), because Windows Smart App Control blocks an unsigned package. The database is a container too. The frontend runs on Windows |
| Database | PostgreSQL 16 + pgvector, Alembic revision **0008**. Tables: `projects`, `project_settings`, `project_origins`, `project_members`, `visitor_sessions`, `conversations`, `messages`, `tool_calls`, `store_connections`, `knowledge_documents`, `knowledge_chunks`, `usage_records` (and the old `connection_test`). Right now it holds 1 knowledge document (the owner's own PDF "Agentic Chatbot Scope (1)", 33 pieces), 18 conversations and 0 usage records |
| AI | `AI_PROVIDER=gemini`, model `gemini-3.5-flash-lite`, **free-tier key: test data only** (D-045). **The free daily quota (500 requests) ran out on 2026-12-03 and resets about 13:30 IST on 2026-12-04**; until then the chat answers "busy" (HTTP 503). Embeddings have their own quota (100 per minute) and still worked |
| Shopify | Dev store `sneak-vt2kztpt.myshopify.com` (currency INR) is connected, token stored encrypted; `check_store` passes (D-055). The first dev store was replaced after Shopify rejected its private token |
| Knowledge base | Works: upload `.txt`, `.pdf`, `.docx` at `/knowledge` (development-only until login). Similarity cut-off 0.60, measured live (D-057) |

## 3. What was built on 2026-12-03 (all decisions are in `DECISIONS.md`)

- **Phases 4 and 5 closed** after a live evaluation: real store 23 of 24 first time, then 47 of 48 after two prompt fixes (gift cards are products; "I cannot look up orders" in the first sentence) (D-059).
- **Scope V2 adopted** (D-060); MCP decision: all tools use direct tool calling, none uses MCP, tool definitions kept MCP-shaped and guarded by tests (D-065).
- **Backend moved to Docker** (D-066) after Smart App Control blocked `uuid_utils`.
- **Model settings** `AI_TEMPERATURE`, `AI_TOP_P` (sent only when set and supported) and a **history size budget** `CHAT_HISTORY_MAX_CHARS` (D-067).
- **Runtime response checks** (D-068): every answer's prices, currencies and links are checked against the tool results and earlier answers; one correction, then a safe message (`RESPONSE_CHECKS=enforce|log|off`). Live: 24 of 24 real-store answers passed untouched.
- **Capability flags** on store adapters and the `unsupported` tool error (D-069); **`compare_products` tool** (D-070); **structured replies** (`reply` kind and product cards, rebuilt from saved tool calls on reload, shown as cards in the chat page, D-071).
- **Usage records** (D-072): migration 0006 applied with the owner's approval; one row per reply (AI requests, tokens, tools, latency, response-check outcome, optional cost estimate via `AI_INPUT_PRICE_PER_MILLION_TOKENS` and `AI_OUTPUT_PRICE_PER_MILLION_TOKENS`); per-project totals in `app/usage.py`.
- **New documents:** `SECURITY.md`, `DATABASE_DESIGN.md`, `SCOPE_V2_GAP_ANALYSIS.md`. Also: the chat page shows clickable links, bold text and bullets safely; unexpected crashes answer a safe JSON 500 with CORS headers (D-058).

## 4. How to run things (Windows, PowerShell, from the repository root)

```powershell
docker compose up -d                                              # database only (Docker Desktop must be running)
docker compose up backend                                         # backend with auto-reload on http://localhost:8000 (API docs at /docs); -d for the background
cd frontend; npm install; npm run dev                             # frontend: / status page, /chat the chat, /knowledge documents
cd ..
docker compose run --rm backend python -m alembic upgrade head   # apply migrations (always show a new one to the owner first)
docker compose run --rm backend python -m pytest -q               # tests (1137); the database must be up
docker compose run --rm backend python -m scripts.check_ai        # real AI connection check (needs quota)
docker compose run --rm backend python -m scripts.check_store     # real Shopify connection check
docker compose run --rm backend python -m scripts.connect_store --status
docker compose run --rm backend python -m evals.run_eval --list
docker compose run --rm backend python -m evals.run_eval --store real --repeat 1 --delay 6   # real-store set (24 cases, about 60 requests)
docker compose run --rm backend python -m evals.run_eval --store mock --delay 8              # fake-store set (37 cases, about 110 requests)
docker compose build backend                                      # rebuild the image after pyproject.toml or uv.lock changes
```

Add Python packages with `uv add <package>` on Windows (updates `pyproject.toml` and `uv.lock`), then `docker compose build backend`.
Do not rely on `uv run python ...` on Windows. Full details and troubleshooting: `DEVELOPMENT_GUIDE.md`.

## 5. Next steps, in order

1. **Commit the 49 uncommitted files** (the owner commits). `backend/uploads/` is Git-ignored; `pypdf` and the Docker files are already in earlier commits.
2. **After the AI quota resets (about 13:30 IST on 2026-12-04), do the live checks that could not be done**, with the backend and frontend running, using test data only:
   - ask the real chat to compare two products (D-070) and to show products (cards in the browser, D-071);
   - confirm a real reply saved a `usage_records` row: `docker exec agentic-chatbot-db psql -U chatbot -d chatbot -c "select * from usage_records order by id desc limit 5"` (D-072); optionally set the two price settings to see a cost estimate;
   - re-run the full fake-store evaluation (`--store mock --delay 8`); the 2026-12-03 run stopped at case 29 of 37 with every earlier case passing except the known Hinglish REVIEW;
   - run the real-store set once more to confirm the compare tool and cards did not disturb it. Do not chat while an evaluation runs (one shared key).
3. **Re-upload the PDF that was deleted by mistake** on 2026-12-03 (a second copy or version of the owner's scope document, 34 pieces; D-059). The page is `http://localhost:3000/knowledge`.
4. **Phase 6 design review with the owner BEFORE any coding.** V2 adds to the plan: platform identification (6.12), customer and anonymous session identity (6.13, open question D-063), the Row-Level Security decision (6.14, D-011), an end-to-end two-project demo with extended isolation tests (6.15), on top of project creation, project settings, public widget ids, the trusted resolver, memberships and roles (6.1 to 6.11). Bring concrete questions and recommendations.
5. **5.13 embedding evaluation**, only if the owner approves the downloads (D-062). Measured sizes (2026-12-03): `multilingual-e5-small` about 493 MB (MIT), `paraphrase-multilingual-MiniLM-L12-v2` about 500 MB (Apache 2.0), English-only `all-MiniLM-L6-v2` about 92 MB, plus PyTorch (the default build is 539 MB plus NVIDIA libraries; the CPU-only build was not measurable) and its libraries. Recommended: test one model in a separate throwaway image, or defer until before production. The Gemini API choice stands (D-057): the right section ranked first for 20 of 20 test questions.
6. **Optional:** enable billing on the Gemini key (D-026, then `GEMINI_KEY_IS_PAID=true`) to remove the daily cap and allow real customer data; summarise dropped history (D-064); trim the system prompt (about 4,100 characters, test limit 4,500); small evaluation fixes (amounts written after the number; return only pieces close to the best score; name sources consistently; keep the assistant off trivia; avoid repeated knowledge searches for vague questions).
7. **Later:** Phase 7 (dashboard, login D-007, real upload permissions, the merchant install flow 4.3, a usage view using `usage_summary`), Phase 8 (widget, our own rate limits), Phase 9 (Magento, BigCommerce, carts, orders, sensitive-action safeguards), Phase 10 (deployment, secret manager, monitoring, retire the invented documents).

## 6. Open decisions that need the owner

| Decision | Recommendation on record |
|---|---|
| D-007 how dashboard users log in | decide before Phase 7 |
| D-011 / task 6.14 Row-Level Security | spike done 2026-12-09; **decided D-081: adopt in Phase 10** (task 10.3); composite foreign keys protect today |
| D-026 paid Gemini or OpenAI key | needed before any real customer data; also ends the daily cap |
| D-062 / task 5.13 local versus API embeddings | keep the API; evaluate before production |
| D-063 / task 6.13 customer identity | anonymous signed session per widget visitor, tied to the project and origin |
| D-064 summarising old history | optional; only if real conversations need it |
| D-010 model choice for production | the OpenAI skip rule for sampling settings must be rechecked then (D-067) |
| D-012 hosting | Phase 10 |

## 7. What is verified, what is not (read this before trusting a claim)

**Verified:** 1137 backend tests in Docker (real PostgreSQL, rolled-back transactions); live runs against the real AI and the real Shopify store on 2026-12-03 (real-store evaluation, knowledge answers, uploads, `check_store`, the Docker backend); the response check on 24 real answers (no false alarms); migration 0006 applied and inspected.

**Only checked offline (fake or scripted AI):** the `compare_products` tool, product cards in the chat page, the structured `reply` field, and usage records written by a real chat reply. A chat without AI quota answers 503 and saves nothing (checked live).

**Known limits of safeguards:** the response check looks only at money amounts with a currency sign or word, currencies and links, not other numbers, prices written after the number ("600 dollars") or policy statements. There is no login, no rate limiting and no Row-Level Security yet (`SECURITY.md` section 11).

## 8. Map of the code

```
backend/app/
  main.py               FastAPI app, CORS, logging, health endpoints; CatchAllErrorsMiddleware sits INSIDE the CORS layer (D-058)
  config.py             all settings (read from .env files; keys are hidden SecretStr values)
  errors.py             AI error answers and the catch-all error middleware
  deps.py               get_current_project_id() (TEMPORARY: always the Default project until Phase 6)
  models.py             tables: projects, conversations, messages, tool_calls, store_connections, knowledge_documents, knowledge_chunks, usage_records
  db_types.py           the pgvector column type
  usage.py              usage records, cost estimate, per-project totals
  schemas.py            API shapes (messages carry an optional `reply`)
  routers/chat.py       POST /api/chat, GET /api/conversations/{id}/messages (also saves tool calls and usage)
  routers/knowledge.py  upload, list, delete documents (development-only until login)
  agent/                loop.py (LangGraph loop + response check), prompts.py, history.py (size budget), grounding.py (price/link rules), reply_info.py (kinds and cards)
  ai/                   OpenAI-compatible service (also Gemini), model_settings.py, fake and scripted AIs, factory
  tools/                five tools (search_products, get_product_details, compare_products, check_inventory, search_knowledge), registry, executor (5 gates), permissions, trusted context
  commerce/             common shapes + adapter contract with Capability flags; mock store; shopify/ (client, mapping, adapter)
  knowledge/            documents.py, chunking.py, embeddings.py, storage.py, service.py, pgvector_kb.py, factory.py, plus INVENTED mock policies (only for a project with no uploads)
  stores/, security/    saving/loading store connections (token encrypted), Fernet crypto
backend/migrations/     Alembic 0001 to 0006
backend/Dockerfile      Linux development image; docker-compose.yml has the `backend` service (profile `app`)
backend/scripts/        check_ai, check_store, connect_store, make_encryption_key
backend/evals/          evaluation cases (37 fake-store, 24 real-store), shared checks, runner (ignores uploaded documents, prints settings and response-check counts)
backend/tests/          1137 tests; conftest.py forces the fake AI, blank keys, the fake store and "no uploaded documents"
frontend/src/           status page, chat page (RichText, ProductCards), knowledge page, lib (api clients, richText parser)
docs/                   see section 11
```

Settings you may meet in `backend/.env` (names only; examples are in `backend/.env.example`): `AI_PROVIDER`, `GEMINI_API_KEY`, `GEMINI_MODEL`, `GEMINI_KEY_IS_PAID`, `AI_MAX_OUTPUT_TOKENS`, `AI_REASONING_EFFORT`, `AI_TEMPERATURE`, `AI_TOP_P`, `AI_INPUT_PRICE_PER_MILLION_TOKENS`, `AI_OUTPUT_PRICE_PER_MILLION_TOKENS`, `CHAT_HISTORY_LIMIT`, `CHAT_HISTORY_MAX_CHARS`, `RESPONSE_CHECKS`, `TOKEN_ENCRYPTION_KEY`, `SHOPIFY_STORE_DOMAIN`, `KNOWLEDGE_*`, `COMMERCE_USE_REAL_STORE` (defaults to true; `false` switches to the invented fake store).

## 9. Rules that must not be broken (they protect customers and the owner)

1. **Project isolation is enforced by backend and database, never by the AI.** The project comes from `get_current_project_id()`; the AI never sees or chooses it; every query filters by it; composite foreign keys stop a message, tool call, usage record or knowledge piece attaching to another project.
2. **Secrets never reach the browser, the AI, logs, chat or Git.** Keys live in the ignored `backend/.env` and root `.env`. Store tokens are stored **encrypted** and bound to their project, platform and shop. Back up `backend/.env`: losing `TOKEN_ENCRYPTION_KEY` means stored tokens cannot be opened. Never paste a key or token into a chat; check files by fingerprint or length, not by printing.
3. **The free Gemini key is for test data only.** Google may read what is sent. A code guard refuses a free key outside `ENVIRONMENT=development`.
4. **Never enable LangSmith or LangChain tracing** (`LANGSMITH_*`, `LANGCHAIN_*`).
5. **Fake data is development-only** (the fake store and the invented policy documents), and the invented documents are never shown for a project with a real store.
6. Text from stores, documents and customers is untrusted data, never instructions. All tool arguments are validated; the AI cannot name a project. Any future MCP tool goes through the same executor gates (D-065).
7. A failed turn saves nothing, so retry is always safe.
8. **Never delete the owner's data to clean up after a test, and never by position** ("the newest document"): delete only by the exact id you just created (this went wrong once, D-059).
9. Never work around a Windows security policy by swapping in other binaries.

## 10. How the owner wants to work

- Plain language; explain concepts; step by step; do not skip phases or make major choices alone.
- **Ask before any download** (name, source, size), **before applying a database migration** (show its SQL first), and before committing. The owner commits and pushes (project-only Git identity, GitHub account `RajWebdesk`).
- Keep `PROJECT_PLAN.md` (tick tasks only when truly verified), `DECISIONS.md` (new D-number per decision), `CHANGELOG.md`, `ARCHITECTURE.md` and the development guide updated as things change.
- Report honestly: say what was verified, what only passed on fakes, and what is still unknown.

## 11. Document index

`PROJECT_SCOPE.md` (Scope V2) · `PROJECT_PLAN.md` · `DECISIONS.md` · `SCOPE_V2_GAP_ANALYSIS.md` · `ARCHITECTURE.md` (includes the tool-interface rules) · `SECURITY.md` · `DATABASE_DESIGN.md` · `TECH_STACK.md` · `DEVELOPMENT_GUIDE.md` · `CHANGELOG.md` (repository root).

## 11a. Phase 9 step 2 status (2026-12-11)
Order lookup is built and tested with fakes (1533 tests pass); migration 0011 applied. Waiting on the owner: create a Shopify custom app on the dev store with ONLY `read_orders` (enable protected customer data access if asked), then run `uv run python -m scripts.connect_store --admin-token` (hidden prompt, never paste the token in chat). Then verify the GraphQL field names in `commerce/shopify/orders.py` against the real store. Next: step 3 (carts).

## 11b. Phase 9 step 3 status (2026-12-11)
Carts built and tested with fakes (1585 tests); migration 0012 applied. Unverified against a real store: Storefront cart queries and the token's checkout scopes. Cart tools are on for any project whose store supports carts until the per-project switch (step 5). Next: step 4 (sensitive-action framework, return eligibility).

## 11c. Phase 9 step 4 status (2026-12-11)
Action framework and return request built and tested with fakes (1638 tests); migration 0013 applied. Not tried in a browser: the Confirm and Cancel buttons in `widget.js`. Pending requests have no dashboard view yet (step 5). Next: step 5 (support escalation, dashboard lists, per-project opt-in switch).

## 11d. Phase 9 step 5 status (2026-12-11)
Support requests, dashboard lists and the two tool switches are built (1661 backend tests; frontend checks clean); migration 0014 applied. The switches default OFF, so the dev Default project gets no order or cart tools until they are turned on (dashboard, or `UPDATE project_settings SET enable_cart_tools = true, enable_order_tools = true WHERE project_id = '00000000-0000-0000-0000-000000000001'`). The dashboard screens are not checked live (Clerk keys still missing). Next: step 6 (BigCommerce adapter; needs a sandbox store from the owner).

## 11e. Phase 9 step 6 status (2026-12-12)
BigCommerce adapter built and tested against a fake (1732 backend tests); migration 0015 applied. One API account token (scopes: Products read-only, Orders read-only, Carts modify, Information and settings read-only); the store hash is stored in `shop_domain`. Field names are from memory of the docs and NOT verified live. Not done: `--platform bigcommerce` in `scripts/connect_store.py` and a platform choice in the dashboard store form (connect via the API with `platform: "bigcommerce"` for now). Owner needs: a BigCommerce sandbox store and API account (token via a hidden prompt, never in chat). Next: step 7 (Magento).

## 11f. Phase 9 step 7 status (2026-12-12)
Magento adapter built and tested against a fake (1858 backend tests); migration 0016 applied. Catalogue, orders, shipments only (no carts). The address rules in `app/commerce/magento/network.py` are the security-critical part; do not loosen them. Field names unverified; configurable-product options untranslated. Not done: `--platform magento` in `scripts/connect_store.py`, platform choice in the dashboard store form. Next: step 8 (cross-platform and safety tests). Owner needs: a Magento test instance (Docker, needs approval to download) for the live check.

## 11g. Phase 9 step 8 status (2026-12-18)
Cross-platform and safety tests done (`tests/test_cross_platform.py`, 1924 backend tests). All of Phase 9 is built against fakes; what is left is live checking (tasks 9.5, 9.15 part, 6.15): Shopify Admin `read_orders` token plus a test order, a BigCommerce sandbox, a Magento test instance, a second Shopify store. Field names for all platforms' orders and carts are unverified until then. Done afterwards: `--platform` in `scripts/connect_store.py` and the platform choice in the dashboard store form (not checked live: no Clerk keys). Demo test data must stay dated relative to now (the return window is real-clock based).

## 11h. Phase 10 status (2026-12-18)
Design note written (`PHASE10_DESIGN.md`): current state, 11 owner questions with recommendations, 11-step build order. NOTHING built yet. Steps 1 to 5 (start-up gate, production image, structured logs, Row-Level Security, address-based limits, headers, audit, storage interface, spend ceilings, CI) need only the owner's approvals; steps 6 onward need the owner's hosting, domain, AI-provider and monitoring decisions. All Phase 7 to 9 work is still uncommitted.
**Step 1 built (2026-12-18):** start-up gate, request ids and JSON logs, production image stage (see CHANGELOG). The production image has not been deployed anywhere; it cannot start against the current superuser database role until step 2. Next: step 2 (Row-Level Security: a migration and a database role, shown to you first).

**Step 2 built (2026-12-18, D-086):** migration 0017 applied (head 0017). Role `chatbot_app` and policies exist; `app/rls.py` sets context at every entry point; `tests/test_row_level_security.py` (18 tests) runs under the role. Suite: 2037 passed, 14 skipped. Not done: chat-path services (`ActionService`, order verification, knowledge) are covered only by the owner-role suite plus their `rls.use` calls, so a missed spot would show as a permission error under the role; to give the app role a login in a real database run `ALTER ROLE chatbot_app WITH LOGIN PASSWORD '...'` by hand. Operator scripts (`manage_members`, `create_demo_projects`) must run with the owner login. Next: step 3 (client-address limits, security headers, dependency audit, access review).

**Step 3 built (2026-12-18, D-087):** migration 0018 applied (head 0018); headers, address hashing and limits, endpoint inventory test, `docs/ACCESS_REVIEW.md`, secrets scan clean. Suite: 2068 passed, 14 skipped. Dependency audit done (results in SECURITY.md; orjson advisories accepted until a fix exists; re-run in CI). Set `TRUSTED_PROXY_HOPS` to the real proxy count at deployment. Next: step 4 (durable file storage, retention clean-up, AI spend ceilings).

**Step 4 built (2026-12-18, D-088):** migration 0019 applied (head 0019). Storage interface and gate, retention module and operator script, AI ceilings. Suite: 2129 passed, 14 skipped. Not done: a cloud storage adapter (needs the hosting choice), a scheduler for `data_retention purge` (needs hosting), ceiling numbers from the owner's monthly cap (question 10), alerts when a ceiling is hit (step 7 monitoring). Next: step 5 (CI; needs the repository host, question 11, and committing the work).

**Step 5 partly built (2026-12-18, D-089):** `python scripts/check_all.py` (`--quick` skips slow checks). Not done: the host's CI workflow file (needs the repository host, question 11) and committing the Phase 7 to 10 work. A container named `loving_mcnulty` (image `402715f66e5c`, unhealthy) was left running from an earlier production-image test; stop it with `docker stop loving_mcnulty` if you do not need it. The development image is older than `uv.lock` (no PyJWT): `docker compose build backend` fixes it; `check_all` works around it.

**Step 6 started (2026-12-18):** only the host-independent preparation exists (`docs/DEPLOYMENT.md`, `backend/.env.production.example`). Blocked on owner answers 1 (hosting and region), 2 (domain), 5 (secrets store), 6 (staging). Nothing is deployed and no account exists.

## 12. Known issues and pitfalls (for the next assistant)

- **Free Gemini quota:** 500 chat requests per day for `gemini-3.5-flash-lite` (`gemini-3.5-flash` only 20; embeddings 100 per minute). A full real-store run uses about 60 requests, a fake-store run about 110, a few chat tests a handful. Heavy evaluations plus chatting exhaust it; a probe call that answers 429 names the wait ("retry in ..."). Never run an evaluation while the owner is chatting.
- **Smart App Control** is ON on this Windows PC (Windows 10 Home build 26100) and refuses unsigned compiled Python files (it blocked `uuid_utils`, which LangGraph needs). That is why the backend runs in Docker. Python run directly on Windows may fail. Diagnose with the Code Integrity log (event id 3077); it is flooded by McAfee entries, so filter on the file name.
- `backend/.env` has about 20 stray prose lines (lines 4 to 32, no `#`, no `=`): the parser prints `python-dotenv could not parse statement` and ignores them; they hold no secrets. Tidy by hand or ask (back the file up first).
- **Shell traps on this PC (cost real time on 2026-12-03):** inline `python - <<EOF` scripts can silently corrupt backslashes (a `\b` in a regex became an invisible backspace character); write scripts to a file with the Write tool, or use the editor tools. `git bash` rewrites `/path` arguments to Docker (copy temporary scripts into the project folder instead, run, then delete them). `bash` may resolve to a WSL shell that is not installed. pytest's `tmp_path` fails on this PC (use `tempfile`). Git `autocrlf` is on, so "LF will be replaced by CRLF" warnings are normal.
- A `docker compose run --rm backend ...` started in the background keeps running if you stop its task: stop the container too (`docker stop <name>`).
- The Windows `.venv` in `backend/` is not used to run anything any more (only `uv add` touches it).
- A stray `package-lock.json` in `C:\Users\rajar` is harmless.
- Shopify: the dev store holds sample products (snowboards, ski wax, a gift card); search is loose; "Online Store channel is locked" for a token-less request is normal for dev stores.
- The system prompt is about 4,100 characters; the length test allows 4,500.
- Vague questions make the assistant call `search_knowledge` up to three times; harmless but wasteful.
- Language: the small model answers a Hinglish delivery question in English about 1 time in 3 (the one standing REVIEW in the fake-store set).
