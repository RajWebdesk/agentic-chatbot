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
- The backend resolves the project from trusted information (public widget ID plus validated origin, then a signed visitor session; built in Phase 6, D-073 and D-078). The AI never chooses a project.
- Management of a project (settings, websites, members) checks the caller's role first: owner, admin or staff (D-080); real login arrives in Phase 7. Row-Level Security is planned for Phase 10 (D-081).
- Every database query, tool call and document search is limited to the resolved project.
- Credentials are stored encrypted, and are never sent to the browser or the AI model.
- Customer messages and uploaded documents are treated as untrusted input.
- Row-Level Security in PostgreSQL will be evaluated in Phase 6.

### Agent and tools (Phases 2-4)

The AI model gets instructions and a list of tools (product search, product details, inventory, knowledge search). When it wants a tool, it asks. The backend validates the request, runs it for the correct project, and gives the result back. LangGraph manages this loop.

### Tool interface: direct calling now, MCP-ready (decision D-065)

Scope V2 asks us to document which tools use direct application tool calling and which use MCP (the Model Context Protocol, a standard plug for sharing tools between AI programs). A Python function shown to a model through its tool-calling interface is **not** automatically an MCP tool.

| Tool | Transport | Runs where |
|---|---|---|
| `search_products` | direct tool calling | inside our backend, through the executor's five gates |
| `get_product_details` | direct tool calling | inside our backend, through the executor's five gates |
| `compare_products` | direct tool calling | inside our backend, through the executor's five gates |
| `check_inventory` | direct tool calling | inside our backend, through the executor's five gates |
| `search_by_picture` | direct tool calling | inside our backend, through the executor's five gates; offered only when picture search is on and the Shopify store's pictures have been read (D-109); asks the AI itself to match looks or a customer's photo |
| `search_knowledge` | direct tool calling | inside our backend, through the executor's five gates |
| `request_human_help` | direct tool calling | inside our backend, through the executor's five gates; records a support request for the dashboard; no store needed, capped per visitor |
| `check_return_eligibility` | direct tool calling | inside our backend, through the executor's five gates; offered with `lookup_order`; read-only, only for an order proved in this chat |
| `request_return` | direct tool calling | as above; PROPOSES a pending action only. The customer's Confirm button (a separate endpoint) is the only way it executes |
| `get_cart` | direct tool calling | inside our backend, through the executor's five gates; offered only when the store platform can hold carts; the cart is the visitor's own, chosen by the backend |
| `change_cart` | direct tool calling | as `get_cart`; cannot pay or place an order, it only gives the store's checkout link |
| `lookup_order` | direct tool calling | inside our backend, through the executor's five gates; offered only to projects that hold the Shopify order-reading token (D-085); the customer's contact is redacted from stored arguments |

**No tool uses MCP today.** The rules:

1. **Our backend is the only thing that executes tools.** The AI provider never runs a tool for us. The model asks, the backend validates (permission, JSON, schema, time limit, result size) and runs it for the project the backend resolved, using the trusted `ToolContext`.
2. **Why not MCP now.** Gemini's OpenAI-compatible endpoint, which we use, supports function calling and describes no MCP support. OpenAI's remote MCP tool belongs to its Responses API and has OpenAI's cloud call the MCP server directly, which would take tool execution out of our checks and send per-request login tokens to the provider. Our four tools live in our own backend, so MCP would add moving parts and no benefit.
3. **If MCP is added later** (for example a merchant's own tool server, or letting support staff use our tools from another AI program): our backend is the MCP client or server, every MCP tool is registered in the same registry and runs through the same five gates with per-project permissions, tool output is untrusted data like any other result, and no credential ever goes into a prompt or to the provider.
4. **Reasons to revisit:** a merchant wants to connect their own MCP server; we want to expose our tools to external AI clients; a tool must run as a separate service for isolation; or a provider's MCP feature meets rule 1 and 3.
5. **How it stays MCP-ready.** A tool is a name, a description and a JSON-schema description of its arguments, which is the same shape as an MCP tool (`name`, `description`, `inputSchema`). `tests/test_tool_mcp_shape.py` checks that every registered tool keeps that shape (valid object schema, unknown fields refused, no project or credential field) and that this table lists every registered tool.

### Store adapters (Phases 4 and 9)

A common interface (for example "search products") with one implementation per platform: Shopify first, then BigCommerce and Magento. The agent only knows the common interface.

**Phase 9, step 1 (2026-12-11).** The interface is split by what a platform can do, so none has to fake what it cannot:

| Group | Declared by capability | Methods | Today |
|---|---|---|---|
| Products | `PRODUCT_SEARCH`, `PRODUCT_DETAILS`, `INVENTORY` (+ `PRICE_SORTING`, `EXACT_STOCK_QUANTITIES`) | `search_products`, `get_product`, `check_inventory` | Shopify, BigCommerce, Magento (no price sorting), mock |
| Orders | `ORDER_LOOKUP` (+ `SHIPMENT_TRACKING`, `RETURN_ELIGIBILITY`, which need it) | `find_order(number, contact)`, `get_order(number)` | Shopify (with the separate Admin token), BigCommerce, Magento, `MockFullAdapter` |
| Carts | `CART_READ`, `CART_WRITE` (needs read) | `get_cart`, `create_cart`, `change_cart` | Shopify, BigCommerce, `MockFullAdapter`. **Not Magento**: a guest cart belongs to the shopper's browser session, so no link can open it |

Platform differences the assistant must answer honestly (all tested in `tests/test_cross_platform.py`): shipment progress is "unknown" on BigCommerce and Magento (only a tracking number, and a link only where the platform stores one); Magento has no price sorting and applies price limits after fetching; Magento configurable-product options are matched by variant name; `RETURN_ELIGIBILITY` is computed by us from order facts on every platform.

Rules: a tool reaches orders and carts only through `order_adapter()`, `cart_reader()` and `cart_writer()`, which answer `UnsupportedCapabilityError` ("this store does not support ...") when the platform does not declare the capability. `capability_problems()` rejects an adapter that declares a capability without its methods, implements methods it does not declare, or declares a capability without the one it depends on. Order, shipment and cart shapes (`app/commerce/models.py`) carry NO email, phone, address, name or payment detail; the customer's contact is an input to `find_order` only (`app/commerce/contact.py` decides whether it matches, the same way for every platform, and an unknown order and a wrong contact are indistinguishable). Every adapter is held to the same rules by `tests/test_commerce_contract.py`; a new platform is added to its `ADAPTERS` table, and to `ORDER_ADAPTERS` / `ALL_ADAPTERS` in `tests/test_cross_platform.py`, which runs the real tools, the order proof and the sensitive-action flow against every adapter.

### Knowledge base / RAG (Phase 5)

Upload, extract text, split into chunks, create embeddings, store in pgvector with `project_id`. At question time: embed the question, search only that project's chunks, give the best chunks to the AI, and show the sources.

### Widget (Phase 8)

A script a business adds to its website. It contains only a public project ID, never secrets. The backend validates origin, session and rate limits.

## 5. Open architecture questions

See the "Open questions" table in `DECISIONS.md` (authentication approach, early `projects` table, Row-Level Security, hosting).
