# Architecture

Describes how the system is put together. Sections marked **(planned)** are not built yet. Update this file as phases are completed.

## 1. Big picture

One central AI platform serves many businesses ("projects"). Each project has its own store, documents, settings, conversations and users. The backend, not the AI, decides which project a request belongs to and what it may access.

```
 Browser (dashboard / chat widget)
        |  HTTPS (JSON)
        v
 Frontend  -- Next.js, React, TypeScript            (port 3000)
        |
        v
 Backend   -- FastAPI (Python)                      (port 8000)
   |  validates request, resolves project, checks permissions
   |-- AI agent (OpenAI + LangGraph)        (planned, Phases 2-3)
   |-- Tools and store adapters             (planned, Phases 3-4, 9)
   |-- Knowledge base processing (RAG)      (planned, Phase 5)
        |
        v
 PostgreSQL + pgvector                              (port 5432, Docker)
```

## 2. What exists today (Phase 1)

| Part | Location | State |
|---|---|---|
| Frontend skeleton with a status page | `frontend/` | Built |
| Chat page (`/chat`) | `frontend/src/app/chat/` | Built (Phase 2); talks to the chat API, remembers the conversation id in the browser |
| Backend with `/health`, `/health/db`, `/dev/db-test` | `backend/app/` | Built |
| Settings loader (reads `.env`) | `backend/app/config.py` | Built |
| Database connection (SQLAlchemy) | `backend/app/db.py` | Built |
| Table models (only a temporary test table) | `backend/app/models.py` | Built |
| Migrations (Alembic) | `backend/migrations/` | Built; `0001` enables pgvector and creates `connection_test`; `0002` adds `projects`, `conversations`, `messages` and the Default project |
| AI service (interface, fake, OpenAI) | `backend/app/ai/` | Built (Phase 2); not yet used by an endpoint |
| Local database in Docker | `docker-compose.yml` | Built |

### Chat API (Phase 2, built)

| Endpoint | Purpose |
|---|---|
| `POST /api/chat` | Send a message (new or existing conversation). Saves the message and the AI reply together, only if the AI answered |
| `GET /api/conversations/{id}/messages` | The whole conversation, oldest first |

Flow of `POST /api/chat`: validate the request, read recent history for the current project, release the database connection, call the AI, then save both messages in one transaction. If the AI fails nothing is saved and the user gets a generic error (504 timeout, 503 otherwise). Interactive docs: <http://localhost:8000/docs>.

### Store adapter and tool shapes (Phase 3, Step A built)

- `app/commerce/adapter.py`: the `CommerceAdapter` contract (search, product details, inventory). The mock store implements it now; Shopify will in Phase 4.
- `app/commerce/factory.py`: `get_commerce_adapter(project_id)` returns the adapter for that project only, or refuses if the project has no store.
- `app/tools/schemas.py`: what the AI may send each tool (no project field, unknown fields refused) and the `ToolResult` it gets back (data or a coded safe error).
- `app/tools/registry.py` and `default_registry.py`: the list of four tools and the descriptions the AI reads. Only tools a project may use are shown to the AI.
- `app/tools/executor.py`: runs one tool request through five gates (permission, JSON, schema, time limit, result size) and always returns a `ToolResult`, never an exception.
- `app/tools/context.py`: the trusted `ToolContext` (project, allowed tools, store and knowledge lookups) that the backend builds. The AI cannot see or change it.
- `app/knowledge/`: the knowledge-base contract and a mock implementation (Phase 5 replaces it with pgvector search).
- `app/ai/`: the AI service can now answer with final text OR tool requests (`generate(messages, tools)`). `ScriptedAIService` is a scripted fake used to test the agent loop without a real model.
- `app/agent/loop.py`: the agent loop (LangGraph). It asks the AI, runs requested tools through the executor, feeds the results back and repeats, with limits on rounds and tools per round. If the AI cannot finish within the limits it is told to answer with what it has, or the customer gets a fixed fallback message. AI failures propagate and nothing is saved.
- `app/agent/prompts.py`: the agent's instructions (what it may do, honesty and safety rules, language).
- **`/api/chat` now uses all of this:** it reads recent history, builds the trusted tool context from the resolved project, runs the agent loop, and then saves the user message, the reply and one `tool_calls` row per tool request in a single transaction. With the fake AI (no key) the chat works but never uses tools; a real model is connected in Phase 3, Step F.

### Store connections (Phase 4, token storage built)

- `app/models.py` `StoreConnection` / table `store_connections`: which shop a project uses, with the access token stored only in encrypted form. One store per project and one project per shop; the shop address must be exactly `<name>.myshopify.com` (checked in code and by the database).
- `app/security/crypto.py`: seals and opens tokens with the key from `TOKEN_ENCRYPTION_KEY`, binding each token to its project, platform and shop.
- `app/stores/connections.py`: `save_store_connection`, `load_store_credentials` (only for the project the backend resolved) and `disable_store_connection`.
- `app/commerce/shopify/`: the Storefront API client (strict address, redirect, timeout and size rules), the mapping functions and the `ShopifyCommerceAdapter`. `app/commerce/factory.py` picks the project's connected store, and the fake store only in development.

### Request flow today

1. The browser loads the page from the frontend.
2. The page calls `GET /health` and `GET /health/db` on the backend. The backend only accepts browser calls from `http://localhost:3000` (CORS).
3. `/health/db` opens a database session, runs a simple query, and checks that the `vector` extension exists. If the database is unreachable it answers `503` after 5 seconds, with no internal details.

## 3. Repository layout

```
.
|-- backend/
|   |-- app/                 FastAPI code (main, config, db, models)
|   |-- migrations/          Alembic migrations
|   |-- tests/               pytest tests
|   `-- pyproject.toml       libraries and Python version
|-- frontend/
|   `-- src/                 Next.js app (pages, components, lib)
|-- docs/                    scope, plan, decisions, guides
|-- docker-compose.yml       local PostgreSQL + pgvector
`-- .env.example             template for local settings
```

## 4. Planned design (from the Project Scope)

### Project isolation (core rule)

- Every project-owned table has a `project_id` column (D-011).
- The backend resolves the project from trusted information (public widget ID plus validated origin and session). The AI never chooses a project.
- Every database query, tool call and document search is limited to the resolved project.
- Credentials are stored encrypted, and are never sent to the browser or the AI model.
- Customer messages and uploaded documents are treated as untrusted input.
- Row-Level Security in PostgreSQL will be evaluated in Phase 6.

### Agent and tools (Phases 2-4)

The AI model gets instructions and a list of tools (product search, product details, inventory, knowledge search). When it wants a tool, it asks. The backend validates the request, runs it for the correct project, and gives the result back. LangGraph manages this loop.

### Store adapters (Phases 4 and 9)

A common interface (for example "search products") with one implementation per platform: Shopify first, then Magento and BigCommerce. The agent only knows the common interface.

### Knowledge base / RAG (Phase 5)

Upload, extract text, split into chunks, create embeddings, store in pgvector with `project_id`. At question time: embed the question, search only that project's chunks, give the best chunks to the AI, and show the sources.

### Widget (Phase 8)

A script a business adds to its website. It contains only a public project ID, never secrets. The backend validates origin, session and rate limits.

## 5. Open architecture questions

See the "Open questions" table in `DECISIONS.md` (authentication approach, early `projects` table, Row-Level Security, hosting).
