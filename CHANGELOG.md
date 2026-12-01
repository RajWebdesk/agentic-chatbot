# Changelog

Important changes to the project, newest first. Format loosely follows "Keep a Changelog".

## [Unreleased] - Phase 3: Central AI Agent and Tool System (in progress)

### Added
- Common store shapes and a `CommerceAdapter` contract (`backend/app/commerce/`), a mock store with a 13-product rupee catalogue (sizes, colours, out-of-stock variants, a sold-out product, deliberate prompt-injection test text), and a per-project adapter lookup that refuses projects with no store.
- Tool argument and result shapes (`backend/app/tools/schemas.py`) for `search_products`, `get_product_details`, `check_inventory` and `search_knowledge`, with input limits and no way for the AI to name a project.
- Shared input check `app/validators.py` (NUL characters).
- 84 new tests (150 backend tests in total).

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
