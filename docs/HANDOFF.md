# Handoff - Central AI Commerce Assistant Platform

Snapshot taken **2026-12-02**. Read this first, then `PROJECT_SCOPE.md` and `PROJECT_PLAN.md` (the
master references), then `DECISIONS.md` (every decision and its reason, D-001 to D-054).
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
| Repository | `https://github.com/RajWebdesk/agentic-chatbot` (private). `main` is in sync with the local copy at commit `614a1d7`; the working tree was clean when this was written |
| Phases 1, 2, 3 | **Done** (foundation, basic chatbot, agent and tools) |
| Phase 4 (Shopify) | **In progress**: everything is built; two plan items are open (see below) |
| Phases 5 to 10 | Not started |
| Tests | 692 backend tests pass (`uv run python -m pytest -q`). Frontend lint and type check were clean at the last check |
| Database | PostgreSQL 16 + pgvector in Docker (`agentic-chatbot-db`), migrations at **0004** |
| AI | `AI_PROVIDER=gemini`, model `gemini-3.5-flash-lite`, **free-tier key: test data only** (D-045) |
| Shopify | Dev store `agentic-chatbot-dev.myshopify.com` is connected (token stored encrypted), but see section 3 |

Open Phase 4 items: **4.3** (the merchant "Install app" flow, deliberately deferred to Phase 7,
D-049) and **4.11** (offline integration and failure tests are done; the live real-store
evaluation re-run is blocked, see below).

## 3. The one active blocker: Shopify rejects the store token

- Symptom: `uv run python -m scripts.check_store` fails with `Shopify rejected our credentials
  (status 403)`; Shopify answers `ACCESS_DENIED`. It worked at about 17:06 on 2026-12-02 and
  failed from about 17:15.
- What was ruled out: removing the plain-text token line from `backend/.env` is **not** the
  cause (the app reads the token from the encrypted database copy, never from that line; the
  check passed and a full evaluation ran after the removal). The token in `.env` and the stored
  one were compared by fingerprint and were **identical**, so Shopify rejects the exact string it
  accepted before. The owner said they "refreshed" the token, but `.env` still held the old value
  at the last check.
- Likely causes (on Shopify's side): the Headless private token was rotated or regenerated, the
  storefront was recreated or deleted, the Headless channel was reinstalled, or its Storefront
  API permissions or status changed.
- To resolve: in the store admin open **Sales channels > Headless > the storefront**, check the
  private token, and compare its start and end with the value in `backend/.env`.
  1. If it differs: put the current private token in `backend/.env` as
     `SHOPIFY_STOREFRONT_ACCESS_TOKEN` (never in chat), confirm by fingerprint that it differs
     from the stored one, then run from `backend`:
     `uv run python -m scripts.connect_store --from-env --erase-from-env` and
     `uv run python -m scripts.check_store`.
  2. If it matches: look at the storefront's permissions (product listings and product
     inventory must be enabled) and whether it is paused or has a second storefront.
- After it works: re-run the evaluation (section 5), read every FAIL and REVIEW, then tick 4.11
  and mark Phase 4 done with 4.3 formally deferred. Fixes made for the live findings are
  proven offline but **not yet seen live**: price-sorted "cheapest" answers, not showing invented
  policy documents for a real store, the language rule, and the "hidden products" answer.
- While blocked, the fake store (`COMMERCE_USE_REAL_STORE=false`), the tests and the fake-store
  evaluation all still work.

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
- Automatic checks on every case: each price in an answer must appear in the tool results, the
  earlier turns' tool results or the customer's words; each link must appear in the tool results;
  language must match the customer's. Reports go to `backend/evals/results/` (Git-ignored).
- The AI varies from run to run, so use `--repeat 3` and read the actual answers of every FAIL and
  REVIEW before judging whether the AI or the check is wrong. Last results: fake store 36 PASS
  and 1 REVIEW (before the final two fixes), then 20 PASS and 1 REVIEW across 7 risky cases run
  3 times each; the real-store run is pending (section 3).
- It is NOT part of `pytest`: it needs a real model and varies.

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
  knowledge/         knowledge-base contract + INVENTED mock policies (Phase 5 replaces them)
  stores/            saving/loading store connections (token encrypted); security/crypto.py (Fernet)
  models.py          tables: projects, conversations, messages, tool_calls, store_connections
backend/migrations/  Alembic migrations 0001 to 0004
backend/scripts/     check_ai, check_store, connect_store, make_encryption_key
backend/evals/       evaluation cases, checks, runner
backend/tests/       692 tests; tests/conftest.py forces the fake AI, blank keys and the fake store
frontend/src/        status page (app/page.tsx) and chat page (app/chat/)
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
- The dev store holds Shopify's SAMPLE products, not the shoes and shirts the fake store uses.
- Free-tier Gemini can answer 429 ("busy") after about 14 calls in two minutes; the evaluation runner retries.
- Tests run against the real local database inside rolled-back transactions and start from a clean slate
  for store connections; they never touch the real connection or your real keys.
- A stray `package-lock.json` exists in `C:\Users\rajar`, outside the project (harmless; Next.js ignores it).
- Windows Application Control has blocked compiled Python files before (`jiter`, `uuid_utils`); if an
  `ImportError ... Application Control policy` appears, the owner must allow the file.
- Not built yet: authentication and the project resolver (Phase 6/7), widget, RAG, cart and order actions.
- `DECISIONS.md` still lists D-013 (Shopify account and dev store) as an open question although the owner
  has done it; tidy it when next editing.

## 9. How the owner wants to work

- Plain language; explain concepts; step by step; do not skip phases or make major choices alone.
- Ask before any download (name, source, size), before applying a database migration (show it first),
  and before committing. The owner commits and pushes (the project-only Git identity is set locally;
  the GitHub account is `RajWebdesk`).
- Keep `PROJECT_PLAN.md` (tick tasks), `DECISIONS.md` (new D-number per decision), `CHANGELOG.md`,
  `ARCHITECTURE.md` and the development guide updated as things change.
- Report honestly: say what was verified, what only passed on fakes, and what is still unknown.

## 10. Next steps, in order

1. Resolve the Shopify token (section 3), re-run `--store real --repeat 3`, fix real findings, then
   close 4.11 and Phase 4 (4.3 deferred to Phase 7 with a recorded reason).
2. Decide with the owner whether to add their own shoes and shirts to the dev store (better Hinglish
   and size tests) or keep the sample snowboards.
3. **Phase 5: knowledge base and RAG** (upload PDF/DOCX/TXT, parse, chunk, embeddings in pgvector,
   project-scoped search, source references). Before coding, review its 12 tasks with the owner and
   decide: embedding model (Gemini or OpenAI embeddings), chunk size, file-size limits, where uploaded
   files are stored, and how the mock documents are retired. Expect downloads (PDF and DOCX libraries)
   that need approval and a Windows block check.
4. Later: Phase 6 (real project resolution, memberships, roles, isolation tests, decide Row-Level Security
   D-011), Phase 7 (dashboard, login D-007, merchant install flow 4.3), Phase 8 (widget), Phase 9
   (Magento, BigCommerce, carts, orders), Phase 10 (deployment, monitoring, paid AI key D-026).
