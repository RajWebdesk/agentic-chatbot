# Handoff - Central AI Commerce Assistant Platform

Snapshot taken **2026-12-02** (updated after the Shopify store swap and the Gemini quota stop). Read this first, then `PROJECT_SCOPE.md` and `PROJECT_PLAN.md` (the
master references), then `DECISIONS.md` (every decision and its reason, D-001 to D-058).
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
| Repository | `https://github.com/RajWebdesk/agentic-chatbot` (private). Uncommitted work at this snapshot: evaluation checker fix and tests, `cases_real.py` header, chat banner, docs, `.claude/launch.json`. The owner commits and pushes |
| Phases 1, 2, 3 | **Done** (foundation, basic chatbot, agent and tools) |
| Phase 4 (Shopify) | **Working, not formally closed**: everything is built and the chat shows real products; two plan items are open (see below) |
| Phase 5 (knowledge base, RAG) | **Built, tested offline and measured live, not formally closed**: upload, extract, chunk, embed, store, search and the `/knowledge` page work; one plan item is open (5.10, the live chat answering from an uploaded document). See section 5b |
| Phases 6 to 10 | Not started |
| Tests | 861 backend tests pass (`uv run python -m pytest -q`); frontend lint and type check are clean |
| Database | PostgreSQL 16 + pgvector in Docker (`agentic-chatbot-db`), migrations at **0005**. Docker Desktop must be running or the chat fails with "could not reach the server" |
| AI | `AI_PROVIDER=gemini`, model `gemini-3.5-flash-lite`, **free-tier key: test data only** (D-045). **The free daily quota (500 requests) was used up on 2026-12-02**; it resets about 14 hours later (section 3) |
| Shopify | Dev store **`sneak-vt2kztpt.myshopify.com`** is connected (token stored encrypted) and works: `check_store` passes and the chat lists real snowboards. The first store was replaced (D-055). Its currency reads INR now (it read USD when first connected) |

Open Phase 4 items: **4.3** (the merchant "Install app" flow, deliberately deferred to Phase 7, D-049)
and **4.11** (offline tests are done; the live real-store evaluation stopped at case 32 of 72 when the
Gemini quota ran out, section 3).

## 3. The one active blocker: the free Gemini daily quota

- Symptom: the chat answers "The assistant is busy or unavailable right now", and the evaluation
  reports `AI provider rate limit or quota reached`. A direct test shows HTTP 429, "Generate content
  requests per day limit exceeded on Free Tier".
- Limits found on 2026-12-02: `gemini-3.5-flash-lite` 500 per day; `gemini-3.5-flash` only 20 per day
  (it works for a plain message and a tool request, the full tool round trip was not confirmed);
  3.1 Pro 0; `gemini-2.5-flash` and `gemini-flash-lite-latest` hit the same 500 cap; other 3.x models
  answered 503 (busy); `gemini-2.5-flash-lite` does not exist for this key. Do not run the chat and
  the evaluation at the same time: they share one key.
- To resolve: wait for the reset and re-run the missing cases slowly (`--only ... --delay 15`, one
  repeat first), or enable billing for the key (D-026; then set `GEMINI_KEY_IS_PAID=true`).
- Then: read every FAIL and REVIEW, then tick 4.11 and mark Phase 4 done with 4.3 formally deferred.
  Fixes made for the live findings are proven offline but **not yet seen live**: price-sorted
  "cheapest" answers (the first real-store question did return the right cheapest board), not showing
  invented policy documents for a real store, the language rule, and the "hidden products" answer.
- Shopify history: the first dev store's private token was rejected (HTTP 403) for reasons inside
  Shopify; a second store worked at once (D-055). The message "Online Store channel is locked" for a
  token-less request is normal for dev stores.
- `COMMERCE_USE_REAL_STORE` defaults to true. Setting it to `false` in `backend/.env` switches the
  chat to the invented fake store (shoes, shirts, made-up policies); it was removed again, so the
  chat uses the real store. Keep it unset unless you want the demo data.

## 4. How to run things (Windows, PowerShell, from the repository root unless stated)

```powershell
docker compose up -d                                   # database (Docker Desktop must be running)
cd backend; uv sync; uv run python -m alembic upgrade head
uv run uvicorn app.main:app --reload --port 8000       # backend; API docs at /docs
cd ..\frontend; npm install; npm run dev               # frontend: / is a status page, /chat is the chat
cd ..\backend; uv run python -m pytest -q              # tests (need the database running)
uv run python -m scripts.check_ai                      # real AI connection check (3 steps)
uv run python -m scripts.check_store                   # real Shopify connection check
uv run python -m scripts.connect_store --status        # is a store connected? (never shows the token)
uv run python -m evals.run_eval --list                 # show the evaluation cases
uv run python -m evals.run_eval --store real --repeat 3   # real-store set; --store mock = the 37 fake-store cases
```

Always run Alembic as `uv run python -m alembic ...` (the plain launcher can be blocked by
Windows Application Control). Details and troubleshooting: `DEVELOPMENT_GUIDE.md`.

## 5. Evaluation (how answer quality is checked)

- `backend/evals/`: 37 fake-store cases (`cases.py`) and 24 real-store cases (`cases_real.py`,
  written for the dev store's SAMPLE snowboard catalogue; update them if its products change).
- Automatic checks on every case (rupee AND dollar amounts; a number in the wrong currency FAILS, D-056): each price in an answer must appear in the tool results, the
  earlier turns' tool results or the customer's words; each link must appear in the tool results;
  language must match the customer's. Reports go to `backend/evals/results/` (Git-ignored).
- The AI varies from run to run, so use `--repeat 3` and read the actual answers of every FAIL and
  REVIEW before judging whether the AI or the check is wrong. Last results: fake store 36 PASS
  and 1 REVIEW (before the final two fixes), then 20 PASS and 1 REVIEW across 7 risky cases run
  3 times each. The real-store run on the new store reached case 32 of 72 (21 numbered cases PASS, no
  FAIL or REVIEW, 2 ERRORs from the quota) before it was stopped; no report file was written (the
  log is `backend/evals/results/_live_run.log`, Git-ignored).
- It is NOT part of `pytest`: it needs a real model and varies.

## 5b. Knowledge base (Phase 5): what exists and what is unproven

- Page `http://localhost:3000/knowledge` (and `GET/POST/DELETE /api/knowledge/documents`): upload .txt, .pdf (with a text layer) or .docx up to 10 MB. **Development-only until login (Phase 7)**: outside development the endpoints answer 403. Uploaded text is sent to Gemini to be embedded, so use TEST documents only on the free key.
- A project with at least one ready document is answered from them in every environment; with none it keeps the old temporary rules (invented documents only in development for a project with no real store). With a real store connected and no uploads the knowledge base is empty and the assistant says it has no information.
- Checked live on 2026-12-02: a real upload through the page worked (3 pieces, real `gemini-embedding-001` vectors), and real similarity scores were measured twice. The second run used a realistic invented 8-section policy in a temporary project (removed afterwards): the right section ranked first for 20 of 20 questions (English, Hinglish, typos); at the 0.60 cut-off 19 of 20 relevant questions are answered and 2 of 10 off-topic ones leak (adjacent product or order questions), 1.2 pieces are returned on average (D-057). The test documents were deleted; the development database holds no documents.
- **Not seen yet:** the real chat answering from an uploaded document (the Gemini CHAT quota was exhausted; it resets about 13:30 IST on 2026-12-03). Re-measure the cut-off with real customer documents and after any embedding model change.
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
backend/scripts/     check_ai, check_store, connect_store, make_encryption_key
backend/evals/       evaluation cases, checks, runner
backend/tests/       861 tests; tests/conftest.py forces the fake AI, blank keys and the fake store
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
- Windows Application Control has blocked compiled Python files before (`jiter`, `uuid_utils`); if an
  `ImportError ... Application Control policy` appears, the owner must allow the file.
- Not built yet: authentication and the project resolver (Phase 6/7), widget, RAG, cart and order actions.

## 9. How the owner wants to work

- Plain language; explain concepts; step by step; do not skip phases or make major choices alone.
- Ask before any download (name, source, size), before applying a database migration (show it first),
  and before committing. The owner commits and pushes (the project-only Git identity is set locally;
  the GitHub account is `RajWebdesk`).
- Keep `PROJECT_PLAN.md` (tick tasks), `DECISIONS.md` (new D-number per decision), `CHANGELOG.md`,
  `ARCHITECTURE.md` and the development guide updated as things change.
- Report honestly: say what was verified, what only passed on fakes, and what is still unknown.

## 10. Next steps, in order

1. When the Gemini CHAT quota is available (or the key is billed): (a) with the backend running and `/knowledge` open, upload a realistic policy file (test data) and ask the chat about it; check the answer names the source; (b) re-run the unfinished real-store evaluation cases (section 3); then tick 5.10, close 4.11 and Phases 4 and 5 (4.3 deferred to Phase 7). Later, re-measure the 0.60 cut-off with real customer documents.
2. Commit the pending work (the owner commits). Remember `backend/uploads/` is Git-ignored and `pypdf` is a new dependency (`uv sync`).
3. Optional small fixes: recognise amounts written after the number ("600 dollars") in the evaluation checker; return only pieces close to the best score; add the `Document > Heading` source to the chat page.
4. Later: Phase 6 (real project resolution, memberships, roles, isolation tests, decide Row-Level Security D-011), Phase 7 (dashboard, login D-007, real upload permissions, merchant install flow 4.3), Phase 8 (widget), Phase 9 (Magento, BigCommerce, carts, orders), Phase 10 (deployment, monitoring, paid AI key D-026, retire the invented documents).
