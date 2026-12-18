# Central AI Commerce Assistant Platform - Project Plan

> Source: Google Doc "Agentic Chatbot Scope", Project Planning V2 (Tab 4). This file is the working copy in the repo and the master roadmap.
> **Aligned with Scope V2 on 2026-12-03 (D-060).** Tasks that V2 added are marked "(V2)"; they are unchecked unless the work already exists. Completed tasks and their notes are unchanged.
> Work proceeds phase by phase. Each phase is tested and its completion criteria met before moving on. Scope changes are documented in `DECISIONS.md`.

## 1. Overview

A central AI-powered commerce assistant that supports multiple e-commerce businesses through one reusable platform. Each business (project) has its own store integration, knowledge base, chatbot settings, conversations, users and permissions. The central AI agent and backend serve all projects while keeping data and actions isolated.

## 2. Development Principles

- Build in small, reviewable steps.
- Keep the AI separate from security, tenant selection and authorization. The backend is responsible for these.
- Never expose platform credentials or secret keys to the browser or the AI model.
- Scope database queries, documents, tools, integrations and conversations to the resolved project.
- Prefer official APIs and reusable platform adapters.
- Test each feature, including failure cases and project isolation.
- Keep documentation and this plan updated.
- Use mock/test data before connecting live commerce data where practical.
- (V2) Claude builds the internal components (system prompts, agent instructions, tool definitions and schemas, Python tool functions, MCP interfaces where required, workflows, integrations, tests); the owner provides requirements, reviews decisions and approves significant changes.
- (V2) The backend, not the LLM, handles authentication, authorization, project and platform identification, and security decisions.
- (V2) Gemini free-tier models are used for initial testing; the architecture must allow switching to OpenAI models for production. PostgreSQL stores application data and pgvector stores and searches embeddings.

## 3. Phase Roadmap

### Phase 1 - Project Foundation
**Goal:** Set up the development environment, application structure and database connection.

- [x] 1.1 Create the repository and initial project structure
- [x] 1.2 Set up the frontend application
- [x] 1.3 Set up the backend application
- [x] 1.4 Configure dependencies and environment variables
- [x] 1.5 Set up PostgreSQL for local development
- [x] 1.6 Implement and verify the backend database connection
- [x] 1.7 Connect frontend and backend
- [x] 1.8 Add basic health-check endpoints/status
- [x] 1.9 Set up Git, ignore files, and initial commit
- [x] 1.10 Add basic developer documentation

**Deliverables:** Running frontend and backend, PostgreSQL connection, environment configuration, repository structure, health checks, setup instructions.
**Completion criteria:** The app runs locally, the frontend can communicate with the backend, and the backend can read/write a test record in the database.

### Phase 2 - Basic AI Chatbot
**Goal:** A working chatbot before introducing commerce tools and complex agent workflows.

- [x] 2.1 Configure the AI provider and model (done 2026-12-02 with Gemini through its OpenAI-compatible endpoint, D-046; OpenAI is supported and will be used later)
- [x] 2.2 Securely configure the API key
- [x] 2.3 Create a reusable AI service
- [x] 2.4 Implement a chat API endpoint
- [x] 2.5 Build the basic chat interface
- [x] 2.6 Store user and assistant messages in the database
- [x] 2.7 Retrieve conversation history
- [x] 2.8 Pass appropriate conversation context to the AI
- [x] 2.9 Add loading, error and retry handling
- [x] 2.10 Test chat, history and error cases
- [x] 2.11 (V2) Manage model settings in the application: provider, model, temperature, token limits and other supported generation parameters (done 2026-12-03, D-067: `AI_TEMPERATURE` and `AI_TOP_P` added next to the existing model, token and reasoning settings, sent only when set and only to models that accept them; settings are global, per-project settings come with 6.3 and 7.12)
- [x] 2.12 (V2) Context-window management: select or summarise older messages and limit history by size (done 2026-12-03, D-067: the history is cut to `CHAT_HISTORY_MAX_CHARS` characters, newest messages first, besides the 20-message limit; summarising the dropped part is an optional later improvement, D-064)

**Deliverables:** Chat UI, chat API, AI service, stored conversations/messages, basic error handling.
**Completion criteria:** A user can chat with the AI, leave and reopen a conversation, and continue with prior context.

### Phase 3 - Central AI Agent and Tool System
**Goal:** Turn the chatbot into an agent that decides when it needs tools and uses their results.

- [x] 3.1 Define the central agent's instructions and boundaries
- [x] 3.2 Define tool schemas and input/output formats
- [x] 3.3 Create a tool registry
- [x] 3.4 Implement backend tool execution and validation
- [x] 3.5 Connect AI tool calling (verified with the real Gemini model, D-046)
- [x] 3.6 Build the agent workflow with LangGraph
- [x] 3.7 Implement the tool-result loop
- [x] 3.8 Enforce tool permissions and required-input validation
- [x] 3.9 Handle tool failures, timeouts and invalid responses
- [x] 3.10 Test tool selection and agent responses (evaluation set: 37 of 37 pass on Gemini, D-047)
- [x] 3.11 (V2) Decide which tools use direct model tool calling and which are exposed through MCP-compatible interfaces, and document it (decided 2026-12-03, D-065: all four tools use direct tool calling and none uses MCP; tool definitions are kept MCP-shaped; rule and table in `ARCHITECTURE.md`, guarded by `tests/test_tool_mcp_shape.py`)
- [x] 3.12 (V2) Structured response types: normal answer, clarification request, product results, tool failure, confirmed action outcome (done 2026-12-03, D-071: the backend decides the kind and attaches product cards built from real tool results; shown as cards in the chat page; `action_outcome` is reserved because no tool changes anything yet; checked live once the daily AI quota allows)
- [x] 3.13 (V2) Runtime response checks: verify prices and links in an answer against the tool results before it is sent (done 2026-12-03, D-068: `app/agent/grounding.py`, one corrective retry then a safe message, `RESPONSE_CHECKS=enforce|log|off`; live: 24 of 24 real-store answers passed untouched)
- [x] 3.14 (V2) Compare-products tool (done 2026-12-03, D-070: `compare_products` takes 2 to 4 product ids and returns them side by side with the price comparison worked out by the tool; tested offline, live check waits for the daily AI quota)
- [x] 3.15 (V2) Record model usage per reply (tokens, latency, estimated cost) in a usage table (done 2026-12-03, D-072: migration 0006 applied with the owner's approval, one `usage_records` row saved with every reply, optional price settings for a cost estimate, per-project totals in `app/usage.py`; checked offline, a real end-to-end reply waits for the daily AI quota)

Initial tools (mock data where necessary): `search_products`, `get_product_details` (including variants), `check_inventory`, `search_knowledge`. V2 also lists comparing products among the MVP product tools (task 3.14).

**Deliverables:** Central agent, reusable tool framework, workflow, validation, tests.
**Completion criteria:** The AI identifies when a tool is needed, calls the right tool with valid parameters, uses its result, asks for missing information, and answers without inventing tool results.

### Phase 4 - Shopify Integration
**Goal:** Connect to a real Shopify store and replace commerce mock data with API data.

- [x] 4.1 Research Shopify API requirements and supported access (D-048, D-053)
- [x] 4.2 Set up a development/test Shopify store (by the owner: agentic-chatbot-dev, replaced on 2026-12-02 by sneak-vt2kztpt, D-055)
- [ ] 4.3 Implement the store authorization/connection flow (deferred to Phase 7 with the merchant dashboard, D-049; until then a store is connected with `scripts/connect_store`)
- [x] 4.4 Store credentials securely (encrypted `store_connections`, D-051)
- [x] 4.5 Build a Shopify API client (verified live on the dev store, D-053)
- [x] 4.6 Implement a Shopify adapter using the common integration interface (verified live on the dev store, D-053)
- [x] 4.7 Implement product search (verified live on the dev store, D-053)
- [x] 4.8 Implement product details and variants (verified live on the dev store, D-053)
- [x] 4.9 Implement inventory/availability checks where supported (verified live on the dev store, D-053)
- [x] 4.10 Connect Shopify functions to the agent tools (factory prefers the connected store; checked end to end, D-053)
- [x] 4.11 Add integration and failure tests (offline end-to-end and failure tests, plus the live real-store evaluation on the new store: 23 of 24 passed first time, the one failure was fixed, and a repeat run passed 47 of 48 with that one fixed too; the four earlier fixes were seen working live, D-054, D-055, D-056, D-059)
- [x] 4.12 (V2) Represent unsupported platform capabilities explicitly in the common commerce adapter interface (done 2026-12-03, D-069: each adapter declares a `Capability` set, tools check it first, new error code `unsupported`)

**Deliverables:** Shopify connection, secure credential handling, adapter, real product search/details, normalized API responses.
**Completion criteria:** The chatbot retrieves accurate products and details from a connected test store and handles API errors safely.

### Phase 5 - Knowledge Base and RAG
**Goal:** Each business uploads its own documents and the chatbot answers from them.

- [x] 5.1 Create document upload API and UI (`POST/GET/DELETE /api/knowledge/documents`, page `/knowledge`; development-only until login, D-057)
- [x] 5.2 Validate file type, size and upload permissions (type by extension AND first bytes, 10 MB, names cleaned; real upload permissions arrive with login in Phase 7, until then the endpoints are development-only)
- [x] 5.3 Extract text from PDFs (`pypdf`; scanned/image-only and password-protected PDFs are refused with a clear message)
- [x] 5.4 Extract text from DOCX files (Python's own zip and XML tools; no extra package)
- [x] 5.5 Support plain text and define supported formats (.txt, .pdf, .docx)
- [x] 5.6 Chunk extracted text (about 800 characters, 100 overlap, headings start new pieces)
- [x] 5.7 Generate embeddings (`gemini-embedding-001`, 768 numbers; checked live)
- [x] 5.8 Store embeddings and metadata in PostgreSQL/pgvector (migration 0005)
- [x] 5.9 Implement project-scoped semantic search (filtered by project inside the SQL query)
- [x] 5.10 Connect knowledge search to the agent (seen live on 2026-12-03: 5 of 5 policy questions answered correctly from an uploaded document, English and Hinglish, with `search_knowledge` confirmed in the database for each, D-059)
- [x] 5.11 Return source references where appropriate (each piece is labelled 'Document > Heading'; the tool tells the AI to name it)
- [x] 5.12 Test retrieval relevance and project separation (separation fully tested against the database; relevance measured live on a realistic 8-section policy: right section first for 20 of 20 questions, 0.60 cut-off kept, D-057; re-measure with real customer documents later)
- [ ] 5.13 (V2) Evaluate local Sentence Transformers versus an embedding API and record the decision (the Gemini embeddings API is in use, chosen with the owner's approval in D-057, without evaluating a local model; open question D-062; download sizes measured 2026-12-03 without downloading: `multilingual-e5-small` about 493 MB (MIT), `paraphrase-multilingual-MiniLM-L12-v2` about 500 MB (Apache 2.0), English-only `all-MiniLM-L6-v2` about 92 MB, `sentence-transformers` itself 0.8 MB plus PyTorch (the default PyPI build is 539 MB plus NVIDIA libraries; the CPU-only build could not be measured) and its libraries; waiting for the owner's approval of the downloads)
- [x] 5.14 (V2) Protect against prompt injection in retrieved documents (tool note, prompt rule and tests with hostile text, D-057 and D-059)

**Deliverables:** Document upload/processing, chunking, embedding storage, semantic retrieval, agent integration, source references.
**Completion criteria:** A business uploads its policies/FAQs and gets grounded answers. Retrieval never returns another project's documents.

### Phase 6 - Multi-Project and Tenant Isolation
**Goal:** Multiple businesses share the platform without mixing data or actions.

- [x] 6.1 Design project and tenant database structures (done 2026-12-07: `PHASE6_DESIGN.md`; migration 0007 applied; D-077)
- [x] 6.2 Implement project creation and management APIs (done 2026-12-07, development-only per D-075; no role checks until 6.10)
- [x] 6.3 Add project settings and configuration (done 2026-12-07, D-077 and D-079: stored and editable through the API; business and assistant name, store notes, temperature, top_p and knowledge limit and cut-off are used for that project only; checked live. The greeting and support email are stored for the widget, Phase 8) (V2: business details, platform, chatbot configuration, model settings and RAG settings per project, project instructions that can never override platform security rules)
- [x] 6.4 Generate public widget identifiers (done 2026-12-07: `projects.public_widget_id`, random, unique; the resolver that uses it is 6.5)
- [x] 6.5 Implement trusted project resolution from widget/session/origin (done 2026-12-07, D-078: `POST /api/session` and `get_chat_session`; checked live) (V2: validate the website origin and the widget session, using trusted server-side mappings)
- [x] 6.6 Assemble project context on the backend (done 2026-12-07, D-079: `app/project_context.py`, built from the resolved session; project id, session, names, notes, model and knowledge settings, platform)
- [x] 6.7 Scope all commerce tools to the resolved project (done 2026-12-07: tools take the project only from the backend `ToolContext`; tested that a project without a store never reaches another project's store; full cross-project demo is 6.15)
- [x] 6.8 Scope knowledge-base retrieval to the resolved project (done 2026-12-07: retrieval filters by the resolved project, with that project's own limit and cut-off; tested; full cross-project demo is 6.15)
- [x] 6.9 Implement project membership (done 2026-12-09, D-080: the `project_members` table, member endpoints, last-owner and admin-cannot-touch-owner rules, operator script)
- [x] 6.10 Implement roles and access control (done 2026-12-09, D-080: owner/admin/staff table, 404 for non-members and 403 for missing permission on every project endpoint; tested with fake users, real login is Phase 7)
- [x] 6.11 Add tenant-isolation and authorization tests (done 2026-12-09: `test_access_roles.py`, `test_tenant_isolation.py`, `test_visitor_sessions.py`, `test_project_in_use.py`; 1334 backend tests)
- [x] 6.12 (V2) Identify the platform connected to each project, and the correct store and credentials, for every request (done 2026-12-07, D-079: the context carries the platform of the project's own ACTIVE connection; the store adapter and credentials are loaded by project id only)
- [ ] 6.13 (V2) (PARTLY done 2026-12-07, D-073 and D-078: anonymous sessions, conversations bound to project AND session; linking to a store customer account is Phase 9) Define and implement customer identity: anonymous customer sessions and authenticated customer identity where available; tie conversations to the project AND the customer/session (open question D-063)
- [x] 6.14 (V2) Evaluate PostgreSQL Row-Level Security and record the decision (D-011) (done 2026-12-09: spike in `PHASE6_DESIGN.md` section 8; D-081 adopts RLS in Phase 10)
- [ ] 6.15 (PARTLY done 2026-12-09: isolation tests extended to the database shape, chat records, store connections and caches; the live two-store demo waits for the owner's second dev store) (V2) Extend the isolation tests to sessions, caches, conversations and tools, and add an end-to-end demo of two projects through the central agent (V2 names this as the MVP proof)
- [x] 6.16 (V2) Write `SECURITY.md` and `DATABASE_DESIGN.md` (done 2026-12-03; `docs/SECURITY.md` and `docs/DATABASE_DESIGN.md`)

**Deliverables:** Project management, trusted project resolver, project context, scoped integrations/tools/RAG, memberships, roles, isolation tests.
**Completion criteria:** At least two projects, possibly on different platforms, with different stores, product data and policies. A user in one project cannot access another project's data, and a customer widget always uses its validated project context. Isolation is enforced by backend/database logic, not merely by AI instructions.

### Phase 7 - Dashboard and Project Management
**Goal:** The management interface for business owners and staff.

Sections: Overview, Projects, Integrations, Knowledge Base, Conversations, AI Configuration, Team and Roles, Usage and Analytics (basic), Platform Settings (V2). Build only the sections each phase needs.

- [ ] 7.1 Build dashboard authentication UI and flows (BUILT 2026-12-11, D-082: Clerk token check, `users` table (0009), `GET /api/me`, sign-in and sign-up pages, protected `/dashboard`; waiting for the owner to create the Clerk application and add the keys, then a live sign-in check)
- [ ] 7.2 Create dashboard layout/navigation (BUILT 2026-12-11: header with project switcher and user button, section links on the project page, back links on conversation pages; not yet checked live)
- [ ] 7.3 Build project list and project creation (BUILT 2026-12-11, type check, lint and build pass; NOT yet checked live: needs the Clerk keys)
- [ ] 7.4 Build project settings and editing (BUILT 2026-12-11, type check, lint and build pass; NOT yet checked live: needs the Clerk keys)
- [ ] 7.5 Implement authorized project switching (BUILT 2026-12-11, type check, lint and build pass; NOT yet checked live: needs the Clerk keys): the switcher lists only the caller's projects; the backend checks every request
- [ ] 7.6 Add integration management UI (BUILT 2026-12-11: Store connection section; not yet checked live)
- [ ] 7.7 Add knowledge-base management UI (BUILT 2026-12-11, D-082: the knowledge API moved to `/api/projects/{id}/knowledge/documents`, signed-in and permission-checked (staff view; owner/admin upload and delete); Knowledge section on the project page; the old development-only `/api/knowledge` and `/knowledge` page are gone; 1369 backend tests; dashboard not yet checked live)
- [ ] 7.8 Add conversation history and review UI (BUILT 2026-12-11: `GET /api/projects/{id}/conversations` (paged) and `/conversations/{id}`, read-only, any member; tool runs show name, result and time only; list and detail pages; not yet checked live)
- [ ] 7.9 Add chatbot/agent configuration UI (BUILT 2026-12-11: the project's own AI values are edited in Settings (step 2); "AI settings in force" shows what is really used and where each value comes from; not yet checked live)
- [ ] 7.10 Add team management and role controls (BUILT 2026-12-11, D-082: migration 0010 `project_invites`, invite by verified email, accept at sign-in, 14-day expiry, cancel; Team section on the project page; backend tested (1365 tests); dashboard not yet checked live: needs the Clerk keys)
- [ ] 7.11 Add basic usage/analytics views (BUILT 2026-12-11: `GET /api/projects/{id}/usage?days=` replies, tokens, tools, latency, answer checks, per day; cost only if prices are set; 1403 backend tests; not yet checked live)
- [ ] 7.12 (V2) Add model/provider configuration controls without exposing secrets (BUILT read-only 2026-12-11: `GET /api/projects/{id}/ai-config` shows provider, model and limits, never keys or prices; provider and model stay platform-wide and are changed on the server)
- [x] 7.13 (V2) Test permissions and project boundaries across the dashboard (done 2026-12-11: `tests/test_dashboard_boundaries.py` checks every project endpoint, read from the API description, for owner, admin, staff, a stranger, a role in another project, no login, and the development header outside development; ids of another project fail through this project's address; a new endpoint without a row fails the suite; 1410 backend tests)
- [ ] 7.14 (V2) Finish the store authorization/connection flow deferred from task 4.3 (BUILT 2026-12-11 as the paste-the-private-token flow, D-049: `PUT/GET/DELETE /api/projects/{id}/store`, the store is checked before anything is saved, token sealed and never returned; 1391 backend tests; a Shopify "Install app" OAuth flow for merchants remains a later option)

**Deliverables:** Dashboard for managing projects, connections, documents, conversations, settings and team access.
**Completion criteria:** An authorized owner/admin can manage their project and chatbot without editing database records directly.

### Phase 8 - Embeddable Chatbot Widget
**Goal:** A business can install the chatbot on its own website.

- [ ] 8.1 Build the widget UI and interaction states (BUILT 2026-12-11, D-083: launcher, panel, typing, error with Retry, keyboard, full screen on phones; checked live on a separate origin)
- [ ] 8.2 Implement widget initialization (BUILT 2026-12-11: one script tag; `app/widget_cors.py`; 9 tests)
- [ ] 8.3 Pass the public project/widget identifier (BUILT 2026-12-11: `data-widget-id`)
- [ ] 8.4 Connect the widget to the chat API (BUILT 2026-12-11: session, chat, 401 renews the session; checked live from http://localhost:5500 against the real backend)
- [ ] 8.5 Persist and restore customer sessions/conversations appropriately (BUILT 2026-12-11: the session token and conversation id are kept in the visitor's browser per widget id; a reload reopens the conversation; a gone conversation is forgotten quietly; "New chat" button; checked live)
- [ ] 8.6 Display product results/cards when available (BUILT 2026-12-11: image, name link, price, stock from the store data; https images only; checked live)
- [ ] 8.7 Support responsive desktop/mobile layouts
- [x] 8.8 Handle network and server errors (done 2026-12-11: clear messages for no connection, refused website, session ended (renewed once), slow-down (Retry waits as long as the server asked, up to a minute), server trouble; Retry never loses the typed message)
- [ ] 8.9 Generate installation instructions/snippet (BUILT 2026-12-11: "Chat widget" section of the project page shows the tag with a copy button; type check and build pass; not checked live, needs the Clerk keys)
- [ ] 8.10 Test on separate demo websites and domains (BUILT 2026-12-11: `demo-sites/site-a` served from its own address and tested live; `test_widget_sites.py` runs three websites through the public paths; a second and third real demo domain with the two Shopify stores remains for task 6.15)
- [x] 8.11 (V2) Implement origin validation and widget session handling, with rate limits (done 2026-12-11, D-084: origin check at session start (step 1 of Phase 6), per-visitor limits per minute and per day, per-project daily cap, new sessions per project per hour; 429 with Retry-After; counted from the database; `app/limits.py`; 10 tests. Not per IP address)
- [x] 8.12 (V2) Verify that every website receives responses for the correct project only (done 2026-12-11: `tests/test_widget_sites.py`: three websites, saved records, cross-reads, wrong-site widget ids, look-alike origins, suspension; 1438 backend tests)

Example snippet (illustrative; final URL and attributes defined during implementation):
`<script src="https://chat.example.com/widget.js" data-project="PUBLIC_PROJECT_ID"></script>`

**Deliverables:** Installable widget, session handling, project association, product presentation, installation instructions.
**Completion criteria:** Two demo sites install the widget and reliably get responses for their own project context. Public IDs are not secrets; origin/session validation, rate limits and backend project resolution are implemented.

### Phase 9 - Additional Platforms and Commerce Actions
**Goal:** Expand beyond Shopify and introduce carefully controlled customer actions. (Design agreed 2026-12-11, D-085: `PHASE9_DESIGN.md`)

Part A - Platform integrations
- [x] 9.1 Define and stabilize the common commerce adapter interface (V2: normalized operations, unsupported capabilities represented explicitly) (done 2026-12-11: order and cart protocols, normalized models with no personal data, contact matching, capability consistency checks, shared contract suite `tests/test_commerce_contract.py`; no adapter declares the new capabilities yet)
- [x] 9.2 Research and implement Magento/Adobe Commerce adapter (catalogue, orders, shipments; NO carts; built against a fake store, field names unverified, see 9.5)
- [x] 9.3 Research and implement BigCommerce adapter (built against a fake store; field names are from memory of the docs and not verified against a real store, see 9.5)
- [x] 9.4 Build capability mapping for platform differences (done 2026-12-12; cross-platform checks 2026-12-18: capability dependencies and per-capability protocols enforced by `capability_problems`; table in `ARCHITECTURE.md`; all four platforms in the table, `tests/test_cross_platform.py`)
- [ ] 9.5 Test adapters against their respective stores/APIs (Magento: fake-store and contract tests pass; the live check needs a test instance. BigCommerce: fake-store and contract tests pass; the live check needs a sandbox store and API account)

Part B - Additional tools (as supported by platform)
- [x] 9.6 Order status lookup (2026-12-11: `lookup_order` tool + `ShopifyOrdersAdapter`; tested with fakes; real-store check waits for the owner's read_orders token and the Shopify field names are unverified)
- [x] 9.7 Shipment/tracking lookup (2026-12-11: shipments with https tracking links inside the order result; same real-store caveat)
- [x] 9.8 Cart retrieval and cart modification (2026-12-11: tools + Shopify carts, tested with fakes; real-store check pending)
- [x] 9.9 Return eligibility checks (2026-12-11: `check_return_eligibility`, from order facts; window counted from the order date, platform default 30 days until per-project policy exists)
- [x] 9.10 Support escalation (2026-12-11: `request_human_help` + dashboard list; no email until a mail provider exists, D-085)

Part C - Sensitive actions and safeguards
- [x] 9.11 (done 2026-12-11: order proof remembered per session in `verified_orders`; earlier: order half 2026-12-11: order number + email/phone, identical answer for unknown and wrong, per-visitor and per-project guess limits, contact redacted from stored arguments; carts and sensitive actions still to do) Identify and verify the relevant customer/order (V2: verify customer identity and order ownership before any sensitive operation)
- [x] 9.12 Check permissions and eligibility server-side (2026-12-11: `app/actions.py`, exercised by the "return request" action only)
- [x] 9.13 Explain the action and ask for confirmation when required (2026-12-11: `app/actions.py`, exercised by the "return request" action only)
- [x] 9.14 Revalidate before execution (2026-12-11: `app/actions.py`, exercised by the "return request" action only)
- [x] 9.15 Execute with safe retries/idempotency where possible (2026-12-11: `app/actions.py`, exercised by the "return request" action only)
- [x] 9.16 Verify the outcome and report it accurately (2026-12-11: `app/actions.py`, exercised by the "return request" action only)

**Deliverables:** Additional adapters, capability-aware tools, order/cart workflows, safeguards for sensitive actions.
**Completion criteria:** Supported actions work on integrated platforms, platform differences are handled, and sensitive actions cannot be performed without the required checks/approval.

### Phase 10 - Production Readiness and Launch
**Goal:** Prepare the platform for secure, reliable real-world use.

- [ ] 10.1 Deploy frontend
- [ ] 10.2 Deploy backend
- [ ] 10.3 Provision and configure production database (RLS part DONE, D-086, migration 0017; hosting and login for the app role remain) (includes the Row-Level Security rollout, D-081: second non-superuser app role, a policy on every project table, project set per transaction, tests under that role)
- [ ] 10.4 Configure secrets securely
- [ ] 10.5 Configure domain and HTTPS
- [ ] 10.6 Set up monitoring and health checks
- [ ] 10.7 Set up error tracking and structured logs
- [ ] 10.8 Implement rate limits and abuse protection
- [ ] 10.9 Review authentication, authorization and access policies (DONE except the Clerk claims re-review; audit run, orjson advisories accepted: D-087, docs/ACCESS_REVIEW.md)
- [ ] 10.10 Run tenant-isolation and security tests
- [ ] 10.11 Test failure/recovery scenarios
- [ ] 10.12 Test performance and load
- [ ] 10.13 Configure database backups and recovery procedure
- [ ] 10.14 Run AI quality/safety evaluations
- [ ] 10.15 Prepare deployment, support and launch documentation
- [ ] 10.16 (V2) Monitor model usage, latency and cost; review RAG quality and tool parameter accuracy in production

**Deliverables:** Production deployment, monitoring, backups, security review, evaluation results, launch checklist.
**Completion criteria:** Critical functional, integration, security, tenant-isolation, recovery and AI evaluations pass; the system is ready for controlled onboarding.

## 4. Cross-Phase Requirements

- **Security:** authentication, authorization, project scope, secure credentials, input validation, safe tool execution.
- **Project isolation:** every project-owned record and operation uses trusted project scope.
- **Testing:** unit, integration, regression, tenant-isolation and AI behaviour tests as appropriate.
- **AI quality:** intent, tool choice, tool parameters, retrieval quality, groundedness, refusals, latency, cost. (V2) Never claim an action succeeded without verifying the result.
- **Reliability:** handle timeouts, unavailable APIs, malformed data and retries without false claims.
- **Documentation:** update setup, architecture, API and operating docs as implementation changes.
- **Version control:** small commits with clear messages at meaningful milestones.

## 5. Recommended Development Workflow

For each task: **Plan** (understand task, dependencies, acceptance criteria) → **Design** (simplest approach, affected files) → **Implement** (only what the task needs) → **Test** (run checks, verify manually) → **Review** (code, security, errors, unintended changes) → **Document** → **Commit** (small, clear) → **Checkpoint** (confirm acceptance criteria before moving on).

Provide Claude with scope, current phase/task, constraints, expected behaviour and acceptance criteria. Do not ask it to build multiple phases in one prompt.

## 6. Phase Dependencies

Phase 1 → 2 → 3 → 4 → 5 → 6 → 7 → 8 → 9 → 10, completed in sequence. Some dashboard design and project data-model groundwork may be discovered earlier.

## 7. Master Progress Tracker

| Phase | Name | Status | Completion checkpoint |
|---|---|---|---|
| 1 | Project Foundation | Done (2026-12-01) | Local app, frontend/backend connection, and DB verified |
| 2 | Basic AI Chatbot | Done (2026-12-01); task 2.1 completed 2026-12-02. V2 additions 2.11 and 2.12 done (D-067) | Chat and persisted history work (verified with the fake AI) |
| 3 | Central AI Agent and Tool System | Done (2026-12-02); committed and pushed. V2 additions 3.11 to 3.15 done (D-065, D-068, D-070, D-071, D-072) | Agent can safely select and execute tools |
| 4 | Shopify Integration | Done (2026-12-03), 4.3 deferred to Phase 7 (D-049). V2 addition 4.12 done (D-069) | Real store product data retrieved accurately (live evaluation 23 of 24, then fixed, D-059) |
| 5 | Knowledge Base and RAG | Done (2026-12-03). V2 addition 5.13 open | Project documents retrieved and used with sources (seen live, D-059) |
| 6 | Multi-Project and Tenant Isolation | Not started | Projects remain isolated across data and tools |
| 7 | Dashboard and Project Management | Not started | Owners/admins can manage projects and settings |
| 8 | Embeddable Chatbot Widget | Not started | Widget installs on separate sites and resolves project correctly |
| 9 | Additional Platforms and Commerce Actions | Not started | Additional adapters/actions work with safeguards |
| 10 | Production Readiness and Launch | Not started | Deployment, security, reliability and evaluations pass |

## 8. Supporting Project Documents

- `docs/PROJECT_SCOPE.md` - product scope, goals, users, features, boundaries, MVP
- `docs/PROJECT_PLAN.md` - this roadmap and progress tracker
- `docs/DECISIONS.md` - decisions made and open questions
- `docs/ARCHITECTURE.md` - system components and data flow
- `docs/TECH_STACK.md` - technologies and why they are used
- `docs/DEVELOPMENT_GUIDE.md` - local setup, commands, workflow
- `docs/HANDOFF.md` - current state and next steps for a new session
- `docs/SCOPE_V2_GAP_ANALYSIS.md` - Scope V2 compared with what is built
- `docs/SECURITY.md` and `docs/DATABASE_DESIGN.md` - required by Plan V2, written 2026-12-03 (task 6.16)
- `CHANGELOG.md` - important changes over time

## 9. MVP Boundary

Foundation and basic chatbot with a configurable LLM provider; a central agent with instructions and a small extensible tool system; one Shopify test-store integration; product search/details and availability where supported; project knowledge-base upload, embeddings (pgvector) and retrieval; multi-project foundation and isolation; a basic authenticated dashboard; an embeddable widget for testing on a website. (V2) The MVP must demonstrate that at least two projects can use the platform without receiving each other's store data, documents, conversations, credentials or tool results.

Not MVP: Magento/BigCommerce, advanced order/cart workflows, autonomous refunds/cancellations, voice, messaging-channel integrations, advanced analytics, multi-agent architecture, dedicated enterprise infrastructure, model fine-tuning.

## 10. Risks and Mitigation

| Risk | Mitigation |
|---|---|
| Scope becomes too large too early | Keep MVP boundaries clear; build one capability at a time |
| AI gives incorrect product/policy information | Ground answers in APIs or retrieved project documents; test and log outcomes |
| Project data leaks across tenants | Trusted project resolution, project-scoped queries, database protections, isolation tests |
| Platform APIs differ | Common adapter interface with platform-specific implementations and capability checks |
| Credentials are exposed | Store secrets securely; never put them in the widget, prompts, logs or client code |
| AI performs unintended actions | Backend validation; permissions, confirmation and verification for sensitive actions |
| API downtime or rate limits | Timeouts, bounded retries, backoff, clear fallback responses, monitoring |
| Wrong platform or store is selected (V2) | Resolve platform and project from trusted backend configuration, never from the AI |
| Unauthorized tool execution (V2) | Validate identity, permissions and project context before every tool runs |
| Model usage becomes expensive (V2) | Record usage and cost, keep the model provider configurable |
| Development becomes hard to follow | Small tasks, acceptance criteria, tests, documentation, checkpoints |

## 11. Definition of Done

A phase is complete only when: all planned tasks are completed or formally deferred with a reason; the completion criteria are verified; relevant tests pass; no known critical issue remains; documentation is updated; changes are reviewed and committed; the master progress tracker is updated.

## 12. Final Project Vision

A business connects its store, configures its AI assistant, uploads its own knowledge and installs a chatbot widget. The central AI assistant understands customer requests, retrieves accurate store and policy information, and uses approved tools to perform supported tasks. Multiple businesses use the same platform while their integrations, data, settings, conversations, permissions and actions remain securely separated.
