# Changelog

Important changes to the project, newest first. Format loosely follows "Keep a Changelog".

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
