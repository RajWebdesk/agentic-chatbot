# Decisions Log

Every technical or scope decision is recorded here, with its date and reason. Open questions are listed at the bottom until they are decided.

## Decided

| ID | Date | Decision | Reason |
|---|---|---|---|
| D-001 | 2026-11-30 | Use a **monorepo**: `backend/`, `frontend/` and `docs/` in one Git repository | One place to version, review and document everything. Simpler for a solo learner |
| D-002 | 2026-11-30 | Run **PostgreSQL (with pgvector) in Docker** for local development | Docker is already installed. Avoids a manual Windows install. Same setup is repeatable on any machine |
| D-003 | 2026-11-30 | Follow `PROJECT_PLAN.md` as the master roadmap, phase by phase, no skipping ahead | Stated in the project documents and by the project owner |
| D-004 | 2026-11-30 | The first commit is made only when the project owner approves it | Project owner asked to be consulted before major steps |
| D-006 | 2026-11-30 | Backend uses **Python 3.12** (already installed at `pythoncore-3.12-64`; 3.14 stays the system default) | AI libraries (OpenAI, LangGraph) are best tested on 3.12. We pin it per project so 3.14 is never used by accident |
| D-014 | 2026-11-30 | Use **uv** to manage the backend Python environment and libraries; Python pinned to 3.12 in `.python-version` and `pyproject.toml` | Already installed, fast, and `uv.lock` records exact versions for repeatable setups |
| D-015 | 2026-11-30 | Local database: `pgvector/pgvector:pg16` (PostgreSQL 16.16, pgvector 0.8.7) via `docker-compose.yml`, published on `127.0.0.1:5432` only. Credentials live in the root `.env` (Git-ignored); `.env.example` is the template | Official image with pgvector included. Localhost-only port keeps the dev database private. Image is about 647 MB on disk |
| D-009 | 2026-12-01 | Use **SQLAlchemy 2.x** (database access) with **psycopg 3** (PostgreSQL driver) and **Alembic** (migrations). Migrations are run with `uv run python -m alembic ...` | Standard FastAPI stack. The plain `alembic` launcher was blocked by Windows Application Control, so we call it through Python instead |
| D-016 | 2026-12-01 | Database settings are read from the root `.env` (shared with Docker) plus optional `backend/.env`; the database URL is built in code, never stored in `alembic.ini` | One password in one Git-ignored place |
| D-017 | 2026-12-01 | Database connections time out after 5 seconds; `/health/db` returns a generic 503 without connection details; `/dev/db-test` exists only when `ENVIRONMENT=development` | A stopped database must not hang requests or leak internals |
| D-018 | 2026-12-01 | The `vector` extension is enabled by the first migration (`0001`) | Every fresh database gets pgvector automatically |
| D-019 | 2026-12-01 | Frontend: **Next.js 16.4.6** (App Router), React 19, TypeScript, ESLint, `src/` folder, `npm`, no Tailwind for now. The starter Google-font import was removed (system fonts instead) | Matches the Scope. Fewer external downloads and no styling framework decision forced yet. Revisit styling (e.g. Tailwind or a component library) before Phase 2 UI work |
| D-020 | 2026-12-01 | The frontend calls the backend directly from the browser (URL from `NEXT_PUBLIC_API_URL`, default `http://localhost:8000`) and shows Backend and Database status; CORS on the backend allows only `http://localhost:3000` | Tests the real browser path. The URL is not a secret. Verified: both OK, database down shows a 503 problem, backend down shows "Could not reach the backend" |
| D-021 | 2026-12-01 | Commits in this project use the Git identity `Raj Gupta <rajgupta.webdesk@gmail.com>`, set **locally** for this repository only (global Git email unchanged). Remote `origin` is `https://github.com/RajWebdesk/agentic-chatbot.git` (private) | Keeps the project's commits tied to the project's own email and GitHub account |
| D-022 | 2026-12-01 | **Phase 1 is complete** (commit `d7ef34f`). Pushing to GitHub is still pending: the saved Windows login belongs to a different GitHub account (403 error) | Recorded honestly so nobody assumes the code is on GitHub yet |
| D-008 | 2026-12-01 | Add a **minimal `projects` table with one default project in Phase 2**. Conversations and messages carry `project_id` from the start | Phase 6 extends the design instead of rewriting it, which lowers the risk of data-isolation mistakes |
| D-023 | 2026-12-01 | **Phases 2 to 6: chat endpoints are open, with no login**, and run only on the local computer. This stage must never be deployed or exposed to the internet | Keeps phase order. Real project resolution (Phase 6) and login (Phase 7) replace it |
| D-024 | 2026-12-01 | Chat UI uses **plain CSS (CSS modules)** with no new styling packages for now | No extra downloads. Easy to restyle in Phase 7 if we adopt a library |
| D-025 | 2026-12-01 | Phase 2 is built and tested against a **fake AI first**; the real OpenAI call is added once the project owner has an API key | The project owner has no OpenAI key yet. The fake AI is needed for tests anyway |

## Open questions

| ID | Question | Needed by | Recommendation |
|---|---|---|---|
| D-005 | Phase 8/9 order: the Scope doc lists Phase 8 as "Additional E-commerce Platforms" and Phase 9 as "Advanced Features". The Plan doc lists Phase 8 as "Embeddable Widget" and Phase 9 as "Additional Platforms and Commerce Actions" | Before Phase 8 (can wait) | Follow the Plan, and update the Scope |
| D-007 | How dashboard users are authenticated in Phase 7 (build our own or use a service like Clerk/Auth0/Supabase Auth). Phases 2-6 are covered by D-023 | Before Phase 7 | Decide together before Phase 7 |
| D-010 | OpenAI chat model and a monthly cost budget (embeddings model can wait for Phase 5). I will check current model names in OpenAI's docs before we choose | Before the real AI call (Phase 2, Step A) | Pick a small, low-cost model for development |
| D-026 | OpenAI API key and billing: project owner does not have a key yet. The key will go only into the ignored `.env` file, never in chat | Before the real AI call | Project owner creates it when ready |
| D-027 | GitHub push: sign in to GitHub as `RajWebdesk` (saved Windows login is for another account) | Whenever the owner is ready | Retry `git push -u origin main` after switching accounts |
| D-011 | Row-Level Security in PostgreSQL | Phase 6 | Design every project-owned table with `project_id` from the start; decide on RLS in Phase 6 |
| D-012 | Hosting for production | Phase 10 | Not urgent |
| D-013 | Shopify Partner account and development store | Phase 4 | Project owner to prepare |
