# Central AI Commerce Assistant Platform

A central AI-powered customer support and shopping assistant that serves multiple e-commerce businesses (projects) from one platform, with strict data isolation between projects.

## Quick start

See [docs/DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md) for full setup. In short:

1. Copy `.env.example` to `.env` and set a database password.
2. `docker compose up -d` starts PostgreSQL with pgvector.
3. In `backend/`: `uv sync`, then `uv run python -m alembic upgrade head`, then `uv run uvicorn app.main:app --reload --port 8000`.
4. In `frontend/`: `npm install`, then `npm run dev`.
5. Open <http://localhost:3000>.

## Structure

- `backend/` - Python + FastAPI (API, AI agent, tools, integrations)
- `frontend/` - Next.js + React + TypeScript (dashboard, chat UI, widget)
- `docs/` - scope, plan, decisions, architecture, tech stack, development guide
- `CHANGELOG.md` - notable changes

## Documents

| Document | Purpose |
|---|---|
| [PROJECT_SCOPE.md](docs/PROJECT_SCOPE.md) | What we are building |
| [PROJECT_PLAN.md](docs/PROJECT_PLAN.md) | Phase-by-phase roadmap and progress |
| [DECISIONS.md](docs/DECISIONS.md) | Decisions made and open questions |
| [ARCHITECTURE.md](docs/ARCHITECTURE.md) | How the parts fit together |
| [TECH_STACK.md](docs/TECH_STACK.md) | Technologies and why |
| [DEVELOPMENT_GUIDE.md](docs/DEVELOPMENT_GUIDE.md) | Setup, commands, troubleshooting |
| [HANDOFF.md](docs/HANDOFF.md) | Current state, blockers, next steps, rules (read this first when picking up the work) |

## Status

Phase 1 (Project Foundation): done. Phase 2 (Basic AI Chatbot): done (real OpenAI key setup deferred). Phase 3 (Agent and Tool System): done. Phase 4 (Shopify Integration): in progress. See the progress tracker in `docs/PROJECT_PLAN.md`.
