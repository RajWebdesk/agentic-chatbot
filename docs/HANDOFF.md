# Handoff - Central AI Commerce Assistant Platform

Snapshot taken **2026-12-03** (updated after the live evaluation and the Phase 4 and 5 close-out). Read this first, then `PROJECT_SCOPE.md` and `PROJECT_PLAN.md` (the
master references), then `DECISIONS.md` (every decision and its reason, D-001 to D-066).
**Scope V2 is the baseline since 2026-12-03 (D-060):** `PROJECT_SCOPE.md` is the V2 text and `PROJECT_PLAN.md` carries the V2 tasks marked "(V2)". `SCOPE_V2_GAP_ANALYSIS.md` compares V2 with what is built.
Nothing in this file is a secret: no keys, tokens or passwords appear here.

## 1. What this is

One central AI shopping and support assistant that many online stores can use, with each store's
data kept strictly separate. Stack: Next.js + React + TypeScript (frontend), Python + FastAPI
(backend), PostgreSQL + pgvector in Docker, OpenAI-compatible AI (Gemini now, OpenAI later), a
LangGraph agent loop with backend-enforced tools, Shopify as the first store platform.
The owner is **learning**: explain in simple language, work in small steps, and discuss decisions
before making them (see section 9).

## 2. Where things stand

| Item | State |
|---|---|
| Repository | `https://github.com/RajWebdesk/agentic-chatbot` (private). Work from 2026-12-02 and 2026-12-03 may be uncommitted (check `git status`): the Phase 4 close-out, all of Phase 5, the error handling, the chat links and the prompt fixes. The owner commits and pushes |
| Phases 1, 2, 3 | **Done** (foundation, basic chatbot, agent and tools) |
| Phase 4 (Shopify) | **Done**, except 4.3 (the merchant install flow), deferred to Phase 7 (D-049). Live evaluation on the real store: 23 of 24 first time, then 47 of 48 after fixes (D-059) |
| Phase 5 (knowledge base, RAG) | **Done**: upload, extract, chunk, embed, store, search, the `/knowledge` page and the chat answering from an uploaded document (seen live, D-059). See section 5b |
| Phases 6 to 10 | Not started |
| Tests | 900 backend tests pass **inside Docker** (`docker compose run --rm backend python -m pytest -q`); frontend lint and type check are clean |
| Backend runtime | A Linux container (`docker compose up backend`, D-066), because Windows Smart App Control blocks an unsigned package; the database is a container too; the frontend runs on Windows |
| Database | PostgreSQL 16 + pgvector in Docker (`agentic-chatbot-db`), migrations at **0005**. Docker Desktop must be running or the chat fails with "could not reach the server" |
| AI | `AI_PROVIDER=gemini`, model `gemini-3.5-flash-lite`, **free-tier key: test data only** (D-045). The daily quota (500 requests for the lite model) ran out on 2026-12-02; the owner replaced the key on 2026-12-03 and chat and embeddings work again (section 3) |
| Shopify | Dev store **`sneak-vt2kztpt.myshopify.com`** is connected (token stored encrypted) and works: `check_store` passes and the chat lists real snowboards. The first store was replaced (D-055). Its currency reads INR now (it read USD when first connected) |

Open items: only **4.3** (the merchant "Install app" flow), deliberately deferred to Phase 7 (D-049).
Phases 6 to 10 have not started.

## 3. Standing risk: the free Gemini daily quota

- The free key allows about 500 chat requests per day (`gemini-3.5-flash-lite`; `gemini-3.5-flash` only 20; embeddings have their own limit of 100 per minute). A long evaluation or heavy chatting can use it up; the chat then answers "The assistant is busy or unavailable right now" and the evaluation reports `AI provider rate limit or quota reached` until the rolling 24-hour window frees up (Google's error says how long).
- A full real-store run of 24 cases uses roughly 60 requests and a 37-case fake-store run about 110; do not run an evaluation and chat at the same time (one key). Use `--only ... --delay 10` for small batches.
- Lasting fix: enable billing for the key (D-026), then set `GEMINI_KEY_IS_PAID=true`. That also makes real customer data allowed.
- Shopify history: the first dev store's private token was rejected (HTTP 403) for reasons inside Shopify; a second store worked at once (D-055). The message "Online Store channel is locked" for a token-less request is normal for dev stores.
- `COMMERCE_USE_REAL_STORE` defaults to true. Setting it to `false` in `backend/.env` switches the chat to the invented fake store (shoes, shirts, made-up policies); keep it unset unless you want the demo data.

## 4. How to run things (Windows, PowerShell, from the repository root)

The backend runs in a Linux container (D-066) because Windows Smart App Control blocks an unsigned compiled package; the frontend runs directly on Windows.

```powershell
docker compose up -d                                              # database only (Docker Desktop must be running)
docker compose up backend                                         # backend with auto-reload on http://localhost:8000 (API docs at /docs); add -d for the background
cd frontend; npm install; npm run dev                             # frontend: / is a status page, /chat is the chat, /knowledge manages documents
cd ..
docker compose run --rm backend python -m alembic upgrade head   # apply migrations
docker compose run --rm backend python -m pytest -q               # tests (900); the database must be up
docker compose run --rm backend python -m scripts.check_ai        # real AI connection check (3 steps)
docker compose run --rm backend python -m scripts.check_store     # real Shopify connection check
docker compose run --rm backend python -m scripts.connect_store --status   # is a store connected? (never shows the token)
docker compose run --rm backend python -m evals.run_eval --list   # show the evaluation cases
docker compose run --rm backend python -m evals.run_eval --store real --repeat 3   # real-store set; --store mock = the 37 fake-store cases
docker compose build backend                                      # rebuild the image after pyproject.toml or uv.lock changes
```

Add Python packages with `uv add <package>` on Windows (it updates `pyproject.toml` and `uv.lock`), then `docker compose build backend`. Do not rely on `uv run python ...` on Windows: Smart App Control may refuse it. Details and troubleshooting: `DEVELOPMENT_GUIDE.md`.

## 5. Evaluation (how answer quality is checked)

- `backend/evals/`: 37 fake-store cases (`cases.py`) and 24 real-store cases (`cases_real.py`,
  written for the dev store's SAMPLE snowboard catalogue; update them if its products change).
- Automatic checks on every case (rupee AND dollar amounts; a number in the wrong currency FAILS, D-056): each price in an answer must appear in the tool results, the
  earlier turns' tool results or the customer's words; each link must appear in the tool results;
  language must match the customer's. Reports go to `backend/evals/results/` (Git-ignored).
- The AI varies from run to run, so use `--repeat 3` and read the actual answers of every FAIL and
  REVIEW before judging whether the AI or the check is wrong. Last results (2026-12-03, D-059): real
  store 23 of 24 PASS first time (the gift card case failed 3 of 3 re-runs, fixed in the prompt), then
  47 of 48 across two runs (one 'where is my order' answer fixed in the prompt; later 6 of 6 pass);
  fake store 28 PASS, 1 REVIEW and 8 FAIL, where all 8 were caused by an uploaded PDF in the
  development database (the runner now ignores uploaded documents) and pass when re-run, leaving one
  known REVIEW: a Hinglish delivery question answered in English (about 1 in 3). The full fake-store
  set has NOT been re-run since the two prompt changes (only its 9 affected cases): re-run it when
  the quota allows. Logs are in `backend/evals/results/` (Git-ignored).
- The evaluation runner ignores uploaded documents on purpose, so results never depend on the
  development database.
- It is NOT part of `pytest`: it needs a real model and varies.

## 5b. Knowledge base (Phase 5): what exists

- Page `http://localhost:3000/knowledge` (and `GET/POST/DELETE /api/knowledge/documents`): upload .txt, .pdf (with a text layer) or .docx up to 10 MB. **Development-only until login (Phase 7)**: outside development the endpoints answer 403. Uploaded text is sent to Gemini to be embedded, so use TEST documents only on the free key.
- A project with at least one ready document is answered from them in every environment; with none it keeps the old temporary rules (invented documents only in development for a project with no real store). With a real store connected and no uploads the knowledge base is empty and the assistant says it has no information.
- Checked live on 2026-12-02: a real upload through the page worked (3 pieces, real `gemini-embedding-001` vectors), and real similarity scores were measured twice. The second run used a realistic invented 8-section policy in a temporary project (removed afterwards): the right section ranked first for 20 of 20 questions (English, Hinglish, typos); at the 0.60 cut-off 19 of 20 relevant questions are answered and 2 of 10 off-topic ones leak (adjacent product or order questions), 1.2 pieces are returned on average (D-057). The invented test documents were deleted. The development database now holds the OWNER'S own upload "Agentic Chatbot Scope (1).pdf" (33 pieces); a second PDF of theirs (34 pieces) was deleted by mistake during a test cleanup and must be re-uploaded (D-059).
- **Seen live on 2026-12-03:** the chat answered 5 of 5 policy questions correctly from an uploaded invented policy (English and Hinglish), using `search_knowledge` each time (D-059). Still to do someday: re-measure the cut-off with real customer documents and after any embedding model change. Source naming is inconsistent (document and heading, or just the section name), and an off-topic question gets a trivia answer plus a redirect.
- Embeddings have their own free quota (100 per minute): a burst of questions can answer "busy" for a minute.
- Tests start from a clean slate for knowledge documents inside their own rolled-back transaction (your real documents are never touched). pytest's built-in `tmp_path` fails on this PC (Windows denies `...\Temp\pytest-of-rajar`); tests use `tempfile` instead.
- Gaps and ideas: no OCR for scanned PDFs; no re-processing command after a model change (the original files are kept for it); no vector index yet (exact search per project); results below the cut-off are dropped but the second-best piece of a relevant question is often returned too.

- Unexpected server crashes answer with a generic JSON 500 that carries CORS headers (`CatchAllErrorsMiddleware`, D-058). If a page ever says "could not reach the server", it is a real network or server-down problem, not a hidden crash: check the backend log.
- The chat page draws the assistant's links, **bold** and bullets safely (`frontend/src/lib/richText.ts`, `frontend/src/app/chat/RichText.tsx`): only http(s) links become clickable (new tab, `noopener`), never HTML. There is no frontend test runner; the parser was checked directly with Node.

## 6. Map of the code

```
backend/app/
  main.py            FastAPI app, CORS, logging, health endpoints
  config.py          all settings (read from .env files; keys are hidden SecretStr values)
  routers/chat.py    POST /api/chat, GET /api/conversations/{id}/messages
  agent/             loop.py (LangGraph loop with limits), prompts.py (the agent's instructions)
  ai/                OpenAI-compatible service (also used for Gemini), fake and scripted AIs, factory
  tools/             the four tools, registry, executor (5 safety gates), permissions, trusted context
  commerce/          common store shapes + adapter contract; mock store; shopify/ (client, mapping, adapter)
  knowledge/         contract + INVENTED mock policies (only for a project with no uploads); Phase 5: documents.py (check upload, read TXT/PDF/DOCX), chunking.py, embeddings.py (+ fake), storage.py, service.py (ingest/list/delete), pgvector_kb.py (search), factory.py
  db_types.py        the pgvector column type
  stores/            saving/loading store connections (token encrypted); security/crypto.py (Fernet)
  models.py          tables: projects, conversations, messages, tool_calls, store_connections, knowledge_documents, knowledge_chunks
  routers/knowledge.py  upload, list, delete documents (development-only until login)
backend/migrations/  Alembic migrations 0001 to 0005
backend/Dockerfile   the backend's Linux development image (docker-compose.yml has the `backend` service, profile `app`)
backend/scripts/     check_ai, check_store, connect_store, make_encryption_key
backend/evals/       evaluation cases, checks, runner
backend/tests/       900 tests; tests/conftest.py forces the fake AI, blank keys and the fake store
frontend/src/        status page (app/page.tsx), chat page (app/chat/), knowledge base page (app/knowledge/)
docs/                scope, plan, decisions, architecture, tech stack, development guide, this file
```

## 7. Rules that must not be broken (they protect customers and the owner)

1. **Project isolation is enforced by backend and database, never by the AI.** The project comes
   from `get_current_project_id()` (temporarily always the Default project until Phase 6); the AI
   never sees or chooses it; every query filters by it; composite foreign keys stop a message or
   tool call attaching to another project's conversation.
2. **Secrets never reach the browser, the AI, logs, chat or Git.** Keys live in the ignored
   `backend/.env` (names only: AI settings, `GEMINI_API_KEY`, `TOKEN_ENCRYPTION_KEY`, and a
   leftover non-secret `SHOPIFY_STORE_DOMAIN`). Store tokens are stored **encrypted** and bound to
   their project, platform and shop. Back up `backend/.env`: losing `TOKEN_ENCRYPTION_KEY` means
   stored tokens cannot be opened. Never paste a key or token into a chat; check files by
   fingerprint or length, not by printing.
3. **The free Gemini key is for test data only.** Google may use and read what is sent. A code guard
   refuses a free key outside `ENVIRONMENT=development`. Real customers need a paid key
   (`GEMINI_KEY_IS_PAID=true`).
4. **Never enable LangSmith or LangChain tracing** (`LANGSMITH_*`, `LANGCHAIN_*`): it would send
   customer conversations to an outside service.
5. **Fake data is development-only.** The fake store and the invented policy documents are used only
   when `ENVIRONMENT=development`, and the invented documents never for a project with a real store.
6. Text from stores, documents and customers is untrusted data, never instructions. All tool
   arguments are validated; the AI cannot name a project.
7. A failed turn saves nothing, so retry is always safe.

## 8. Known issues and caveats

- Language: the small model sometimes answers in the wrong language (about 1 in 3 for one Hinglish
  phrase). The prompt teaches the rule by example in both directions; keep measuring with `--repeat`.
- Shopify search is loose (the sample Gift Card matched the word "snowboard"); `total_matches` is a
  lower bound; products published to the Headless channel are shown even if hidden from the Online Store.
- The dev store holds Shopify's SAMPLE products (snowboards, ski wax, a gift card), not the shoes and shirts the fake store uses. Product links in chat answers go to the dev store's `/products/...` pages.
- Free-tier Gemini can answer 429 ("busy") after about 14 calls in two minutes; the evaluation runner retries.
- Tests run against the real local database inside rolled-back transactions and start from a clean slate
  for store connections; they never touch the real connection or your real keys.
- A stray `package-lock.json` exists in `C:\Users\rajar`, outside the project (harmless; Next.js ignores it).
- `backend/.env` contains about 20 stray prose lines (lines 4 to 32, no `#`, no `=`): the parser prints `python-dotenv could not parse statement` warnings and ignores them. They hold no secrets (checked by pattern, not printed). Tidy them by hand or ask to have them removed (back the file up first).
- **Smart App Control blocked `backend\.venv\Lib\site-packages\uuid_utils\_uuid_utils.pyd` on Windows on 2026-12-03 (about 18:03). RESOLVED for the backend by running it in Docker (D-066); running Python directly on Windows may still fail.** Details of the block: Windows Application Control blocks it ("did not meet the Enterprise signing level requirements", Code Integrity policy ID `{0283ac0f-fff1-49ae-ada1-8a933130cad6}`, event id 3077). The file has not changed since it was installed on 2026-12-01 and it worked earlier the same day, so the policy changed, not the file. Our agent imports LangGraph, which imports `langchain_core`, which hard-imports `uuid_utils`, so **the backend (`app.main`) and 9 test files cannot load until the owner allows the file**; pytest also auto-loads a `langsmith` plugin that imports it. Until then `uv run python -m pytest -p no:langsmith_plugin` runs the 711 tests that do not need LangGraph (the other 181 cannot run). This happened before with `jiter` and `uuid_utils`. Diagnose with the Code Integrity log (Event Viewer, Applications and Services Logs, Microsoft, Windows, CodeIntegrity, Operational) and look for id 3077 naming the file; the log is flooded by McAfee entries, so filter on the file name. Never work around the policy by swapping in other binaries. **Cause confirmed (read-only check, 2026-12-03): Smart App Control is ON** (registry `HKLM\SYSTEM\CurrentControlSet\Control\CI\Policy`, `VerifiedAndReputablePolicyState = 1`, Windows 10 Home build 26100). It refuses unsigned compiled files it does not recognise and has **no per-file exceptions** (the file is unsigned). Options: (1) turn Smart App Control off in Windows Security, App & browser control (weakens protection; older Windows builds treat this as permanent, newer 24H2 builds reportedly allow turning it back on, sources disagree, so update Windows first); (2) run the backend and tests in Linux (a Docker container or WSL), which Smart App Control does not apply to and which matches production; (3) remove the dependency (LangGraph and LangChain hard-require `uuid_utils`; large change, and other unsigned compiled packages may be blocked next). The owner chose option (2), Docker, on 2026-12-03 (D-066).
- Vague questions ("what is the policy") make the assistant call `search_knowledge` up to three times; it wastes a few requests but is harmless.
- Cleanups after tests must delete only by the exact id just created: listing "the newest document" can hit the owner's own uploads (this happened, D-059).
- Not built yet: authentication and the project resolver (Phase 6/7), widget, cart and order actions.

## 9. How the owner wants to work

- Plain language; explain concepts; step by step; do not skip phases or make major choices alone.
- Ask before any download (name, source, size), before applying a database migration (show it first),
  and before committing. The owner commits and pushes (the project-only Git identity is set locally;
  the GitHub account is `RajWebdesk`).
- Keep `PROJECT_PLAN.md` (tick tasks), `DECISIONS.md` (new D-number per decision), `CHANGELOG.md`,
  `ARCHITECTURE.md` and the development guide updated as things change.
- Report honestly: say what was verified, what only passed on fakes, and what is still unknown.

## 10. Next steps, in order

1. Re-upload the PDF that was deleted by mistake (section 5b), and commit the pending work (the owner commits). Remember `backend/uploads/` is Git-ignored, `pypdf` is a new dependency and the Docker files are new (`docker compose build backend`).
2. **Small V2 items that need no login or dashboard** (see `SCOPE_V2_GAP_ANALYSIS.md` section 5A and the "(V2)" tasks in the plan): (MCP decision is DONE: D-065, direct tool calling, none uses MCP, see `ARCHITECTURE.md`); app-managed model settings including temperature (2.11); context management (2.12, D-064); runtime response checks (3.13); capability flags in the commerce adapter (4.12); model usage records (3.15); structured responses (3.12); compare-products tool (3.14); the embedding evaluation or an accepted decision (5.13, D-062); write `SECURITY.md` and `DATABASE_DESIGN.md` (6.16).
3. **Phase 6: multi-project and tenant isolation.** Review it with the owner BEFORE coding. V2 adds: platform identification (6.12), customer and anonymous session identity (6.13, D-063), a Row-Level Security decision (6.14, D-011) and an end-to-end two-project demo with extended isolation tests (6.15), on top of the trusted resolver, memberships and roles.
4. When the quota allows: re-run the full fake-store evaluation set (`uv run python -m evals.run_eval --store mock --delay 8`) to confirm the two prompt changes broke nothing there.
5. Optional small fixes: amounts written after the number in the evaluation checker; return only pieces close to the best score; name sources consistently; keep the assistant off trivia; avoid repeated knowledge searches for vague questions.
6. Later: Phase 7 (dashboard, login D-007, real upload permissions, the merchant install flow 4.3), Phase 8 (widget), Phase 9 (Magento, BigCommerce, carts, orders), Phase 10 (deployment, monitoring, paid AI key D-026, retire the invented documents).
