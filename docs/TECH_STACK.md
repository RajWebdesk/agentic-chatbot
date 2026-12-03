# Tech Stack

What we use and why. Versions are the ones installed during Phase 1 (2026-12-01). The exact backend versions are locked in `backend/uv.lock`, and the frontend versions in `frontend/package-lock.json`.

## In use now

| Area | Technology | Version | Why |
|---|---|---|---|
| Frontend framework | Next.js (App Router) | 16.4.6 | Required by the Scope. Handles pages, routing and the dashboard |
| UI library | React | 19.3 | Used by Next.js |
| Frontend language | TypeScript | 5.x | Catches mistakes before the code runs |
| Frontend checks | ESLint | 9.x | Finds common code problems |
| Backend framework | FastAPI | 0.165+ | Required by the Scope. Fast, automatic API docs, built-in request validation |
| Backend server | Uvicorn | 0.55 | Runs FastAPI |
| Settings | pydantic-settings | 2.16 | Reads and validates settings from `.env` |
| Database | PostgreSQL | 16.16 | Required by the Scope. Reliable relational database |
| Vector search | pgvector | 0.8.7 | Lets PostgreSQL search document chunks by meaning (RAG, Phase 5) |
| Database access | SQLAlchemy | 2.1 | Standard Python way to talk to PostgreSQL safely (D-009) |
| Database driver | psycopg | 3.3 | Connects Python to PostgreSQL |
| Migrations | Alembic | 1.20 | Tracks and applies table changes in order |
| Python | Python | 3.12 | Best library support for AI tools (D-006) |
| Python environment | uv | 0.12 | Fast installs, locked versions (D-014) |
| AI provider library | openai (Python) | 3.60 | Official OpenAI client. Used only inside `app/ai/openai_service.py` (D-029) |
| Agent workflow | LangGraph | 1.2.25 | The agent loop (D-043). Installed with LangChain core pieces; tracing (LangSmith) is never enabled |
| Encryption | cryptography (Fernet) | 51.0 | Seals store access tokens before they are saved (D-051) |
| HTTP client | httpx2 | 2.17 | Calls Shopify's Storefront API (already installed for the OpenAI library, now declared) |
| Backend tests | pytest, httpx | 9.2 | Automatic tests |
| Local services | Docker Desktop + Compose | 29.x | Repeatable local database (D-002) and, since D-066, the Linux container the backend runs in (Windows Smart App Control blocks some unsigned compiled Python packages) |
| Version control | Git | 2.53 | History and safe changes |

## Planned (not installed yet)

| Area | Technology | Phase | Purpose |
|---|---|---|---|
| AI model access | OpenAI API (supported; key and model not chosen yet) | 2 | Chat and embeddings (models to be chosen, D-010). Gemini is used first through its OpenAI-compatible endpoint (D-045) |
| Commerce | Shopify API | 4 | First store integration |
| Documents | PDF and DOCX text extraction libraries (to be chosen) | 5 | Knowledge base |
| Authentication | To be decided (D-007) | 2 to 7 | Dashboard login and roles |
| Styling | To be decided | before 2 | Chat UI and dashboard look |
| Hosting, monitoring | To be decided (D-012) | 10 | Deployment |

## Rules for adding technology

Add a library only when a task needs it. Record the choice and the reason in `DECISIONS.md`, and update this file.
