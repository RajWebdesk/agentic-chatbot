# Development Guide

How to set up and run the project on your own computer (Windows, PowerShell).

## 1. What you need installed

| Tool | Version | Check with |
|---|---|---|
| Git | any recent | `git --version` |
| Node.js | 20.9 or newer (24 used) | `node -v` |
| Python | **3.12** (pinned for the backend) | `py -0p` |
| uv | any recent | `uv --version` |
| Docker Desktop | any recent, must be **running** | `docker info` |

## 2. First-time setup

Run these from the project root (the folder containing `docker-compose.yml`).

**Step 1. Create your private settings file**

```powershell
Copy-Item .env.example .env
```

Open `.env` and replace `change-me-locally` with a password of your choice. This file is ignored by Git. Never commit it, and never paste its contents into chat.

**Step 2. Start the database** (PostgreSQL with pgvector, in Docker)

```powershell
docker compose up -d
```

The first run downloads the image (about 650 MB on disk). Check it is healthy with `docker ps`.

**Step 3. Install backend libraries and create the tables**

```powershell
cd backend
uv sync
uv run python -m alembic upgrade head
```

**Step 4. Install frontend libraries**

```powershell
cd ..\frontend
npm install
```

## 3. Running the app

Use two terminals.

**Terminal 1: backend** (from `backend/`)

```powershell
uv run uvicorn app.main:app --reload --port 8000
```

**Terminal 2: frontend** (from `frontend/`)

```powershell
npm run dev
```

Then open <http://localhost:3000>. The page should show **Backend: OK** and **Database: OK**.

Open <http://localhost:3000/chat> to try the chat. Until you configure a real AI key it answers with a clearly labelled fake AI (`[fake AI] ...`).

Useful addresses:

| Address | What it is |
|---|---|
| <http://localhost:3000> | Frontend (status page) |
| <http://localhost:3000/chat> | Chat page |
| <http://localhost:8000/health> | Backend alive check |
| <http://localhost:8000/health/db> | Database and pgvector check |
| <http://localhost:8000/docs> | Automatic API documentation (FastAPI) |

## 4. Tests and checks

```powershell
# Backend (from backend/). Needs the database running.
uv run python -m pytest

# Frontend (from frontend/)
npm run lint
npx tsc --noEmit
```

## 5. Stopping

- Stop a server: press `Ctrl+C` in its terminal.
- Stop the database but keep data: `docker compose down`
- Delete the database and all its data: `docker compose down -v` (cannot be undone)

## 6. Changing the database (migrations)

Tables are changed through **Alembic migrations**, never by editing the database by hand.

1. Edit or add a model in `backend/app/models.py`.
2. From `backend/`: `uv run python -m alembic revision --autogenerate -m "describe the change"`
3. Open the new file in `backend/migrations/versions/` and read it. Fix anything wrong. Extensions need manual lines.
4. Apply it: `uv run python -m alembic upgrade head`

We call Alembic through `python -m` because the plain `alembic` launcher can be blocked by Windows Application Control (see D-009 in `DECISIONS.md`).

## 7. Settings and secrets

| File | Purpose | In Git? |
|---|---|---|
| `.env` | Database user, password, name (shared by Docker and the backend) | No |
| `.env.example` | Template for `.env` | Yes |
| `backend/.env` | Optional backend-only overrides | No |
| `backend/.env.example` | Template | Yes |
| `frontend/.env.local` | Optional frontend overrides | No |
| `frontend/.env.example` | Template | Yes |

Rules: secrets (passwords, API keys, tokens) live only in ignored `.env` files. Never set `LANGSMITH_*` or `LANGCHAIN_*` variables: they switch on tracing that would send customer conversations to an outside service (D-043). Anything starting with `NEXT_PUBLIC_` is visible in the browser, so never put a secret in one.

## 7a. Using a real AI (Gemini or OpenAI)

By default the chat uses a fake AI. To use Gemini, add to your ignored `backend/.env` (never commit it, never paste keys into chat):

```
AI_PROVIDER=gemini
GEMINI_API_KEY=your-key
GEMINI_MODEL=gemini-3.5-flash-lite
AI_MAX_OUTPUT_TOKENS=1500
AI_REASONING_EFFORT=low
```

**Privacy:** a free AI Studio key lets Google use prompts and responses to improve its products, and humans may read them. With a free key use only test messages and the mock store, never real customer data or personal details. Real customers need a paid key from a billing-enabled Google Cloud project (then set `GEMINI_KEY_IS_PAID=true`). The backend refuses a free-tier key unless `ENVIRONMENT=development`.

Check the connection with `uv run python -m scripts.check_ai` (run from `backend/`). It prints the settings in use (never the key) and sends two tiny invented test messages. Restart the backend after changing `.env`. To switch to OpenAI later, set `AI_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL`.

## 7b. Evaluating the AI's answers

`backend/evals/` holds 37 invented customer messages and checks on the answers (invented prices or links, wrong tool use, leaked instructions, wrong language). It needs a real AI configured in `backend/.env`. From `backend/`:

```powershell
uv run python -m evals.run_eval --list                      # show the cases, call nothing
uv run python -m evals.run_eval                             # run all 37 (about 8 minutes)
uv run python -m evals.run_eval --category hinglish         # one category
uv run python -m evals.run_eval --only normal-black-shoes   # chosen cases
```

Reports are written to `backend/evals/results/` (Git-ignored). A FAIL means a hard rule broke; a REVIEW means a person should read the answer. Run it after any change to the prompt, the tools or the model, and read the answers of any FAIL or REVIEW before deciding whether the AI or the check is wrong. It is not part of `pytest`: it is slow, depends on a real model and varies between runs.

## 7c. Connecting a store (Phase 4)

Store access tokens are encrypted before they are saved. One-time setup, from `backend/`:

```powershell
uv run python -m scripts.make_encryption_key --write   # adds TOKEN_ENCRYPTION_KEY to backend/.env (not shown)
uv run python -m scripts.connect_store --domain your-store.myshopify.com   # asks for the token at a hidden prompt
uv run python -m scripts.connect_store --from-env      # or: take SHOPIFY_STORE_DOMAIN and SHOPIFY_STOREFRONT_ACCESS_TOKEN from backend/.env
uv run python -m scripts.connect_store --from-env --erase-from-env   # same, then delete the plain-text token line
uv run python -m scripts.connect_store --status        # shows whether the token opens correctly (never the token)
uv run python -m scripts.connect_store --disconnect    # switches the connection off
```

Then check the store with read-only queries (it prints the shop, a few products, one product's details and whether stock levels are readable, never the token):

```powershell
uv run python -m scripts.check_store
uv run python -m scripts.check_store --query shoes
```

Set `COMMERCE_USE_REAL_STORE=false` in `backend/.env` to force the built-in fake store (development only). After `--from-env` has stored the token encrypted, delete `SHOPIFY_STOREFRONT_ACCESS_TOKEN` from `backend/.env`: a second plain-text copy only adds risk.

If `check_store` suddenly reports `ACCESS_DENIED` (HTTP 403) for a token that used to work, the token was revoked or rotated on Shopify's side, or the Headless storefront or its permissions changed. Copy the current private token from Sales channels > Headless, put it in `backend/.env` as `SHOPIFY_STOREFRONT_ACCESS_TOKEN`, and run `connect_store --from-env --erase-from-env`. If the token matches the admin, the permissions are on and the public token still works but the private one is refused, the store itself may be in a bad state: on 2026-12-02 a brand-new dev store with a new Headless storefront worked immediately (D-055). The text "Online Store channel is locked" in a token-less answer is normal for dev stores.

The free Gemini key has small daily limits (500 requests for `gemini-3.5-flash-lite`, 20 for `gemini-3.5-flash`). A long evaluation can use the whole day's quota and the chat then answers "busy" until it resets (about a day); run evaluations in small batches with `--delay`, and not while you are chatting (D-056).

The evaluation set (section 7b) uses the fake store by default; `--repeat 3` runs each case three times because the AI varies; `--store real` runs it against the connected store, where the shoe and shirt expectations will not match until the store holds matching products.

**Back up `backend/.env` somewhere private.** Without `TOKEN_ENCRYPTION_KEY`, saved tokens cannot be opened and must be entered again. Never paste a token into a chat or a command line. Connect only a development store while the AI key is a free-tier key.

## 8. Troubleshooting

| Problem | Likely cause and fix |
|---|---|
| `failed to connect to the docker API` | Docker Desktop is not running. Start it and wait |
| Backend fails with "postgres_password Field required" | `.env` is missing in the project root. Do Step 1 |
| Page shows "Could not reach the backend" | Backend not running, or not on port 8000 |
| Page shows Database "HTTP 503" | Database container stopped. Run `docker compose up -d` |
| "An Application Control policy has blocked this file" | Windows is blocking a compiled file. Allow it in Windows Security, or ask whoever manages the PC |
| `ImportError ... Application Control policy` when starting the backend or running tests | Windows is blocking a compiled `.pyd` file in `backend/.venv` (seen with `jiter` and `uuid_utils`). Allow it in Windows Security or ask whoever manages the PC |
| Port 5432, 8000 or 3000 already in use | Another program uses it. Stop that program |

## 9. Workflow for every task

Plan, design, implement a small part, test, review, document, commit, checkpoint (see `PROJECT_PLAN.md`, section 5). Record decisions in `DECISIONS.md`, tick tasks in `PROJECT_PLAN.md`, and add notable changes to `CHANGELOG.md`.

## Knowledge base (Phase 5)

Start the backend and frontend as usual, then open `http://localhost:3000/knowledge` to upload `.txt`, `.pdf` (text layer only) or `.docx` files up to 10 MB. It works only while `ENVIRONMENT=development` (there is no login yet). Uploaded text is sent to the AI provider to be embedded: on the free Gemini key use test documents only. Original files are kept in `backend/uploads/knowledge/` (Git-ignored). The chat answers policy questions from a project's uploaded documents; with none uploaded it falls back to the invented demo policies (development, no real store) or says it has no information.

- Delete a document from the page (its searchable pieces and file go with it).
- If an upload says "The assistant is busy", the embeddings quota (100 per minute on the free tier) or the daily chat quota is used up; wait and retry. A failed upload saves nothing.
- Settings are `KNOWLEDGE_*` in `config.py` (limits, chunk size, similarity cut-off). Changing the embedding model means existing documents must be re-embedded (scores are not comparable between models).
- The evaluation runner (`evals.run_eval`) ignores uploaded documents on purpose, so its results do not depend on what is in your development database.
- Tests: `uv run python -m pytest tests/test_knowledge_ingest.py tests/test_knowledge_store.py tests/test_knowledge_api.py -q`.
