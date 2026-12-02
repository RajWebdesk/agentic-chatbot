# Central AI Commerce Assistant Platform - Project Plan

> Source: Google Doc "Agentic Chatbot Scope" (Project Planning tab). This file is the working copy in the repo and the master roadmap.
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

Initial tools (mock data where necessary): `search_products`, `get_product_details`, `check_inventory`, `search_knowledge`.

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
- [ ] 4.11 Add integration and failure tests (offline end-to-end and failure tests done; the live real-store evaluation is only partly re-run: the Gemini free daily quota ran out at case 32 of 72, so the cases after it, including the four fixes not yet seen live, still need a run, D-054, D-055, D-056)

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
- [ ] 5.10 Connect knowledge search to the agent (built and tested through the `search_knowledge` tool and the factory; the live chat answering from an uploaded document has NOT been seen yet because the Gemini chat quota ran out)
- [x] 5.11 Return source references where appropriate (each piece is labelled 'Document > Heading'; the tool tells the AI to name it)
- [x] 5.12 Test retrieval relevance and project separation (separation fully tested against the database; relevance measured live on a realistic 8-section policy: right section first for 20 of 20 questions, 0.60 cut-off kept, D-057; re-measure with real customer documents later)

**Deliverables:** Document upload/processing, chunking, embedding storage, semantic retrieval, agent integration, source references.
**Completion criteria:** A business uploads its policies/FAQs and gets grounded answers. Retrieval never returns another project's documents.

### Phase 6 - Multi-Project and Tenant Isolation
**Goal:** Multiple businesses share the platform without mixing data or actions.

- [ ] 6.1 Design project and tenant database structures
- [ ] 6.2 Implement project creation and management APIs
- [ ] 6.3 Add project settings and configuration
- [ ] 6.4 Generate public widget identifiers
- [ ] 6.5 Implement trusted project resolution from widget/session/origin
- [ ] 6.6 Assemble project context on the backend
- [ ] 6.7 Scope all commerce tools to the resolved project
- [ ] 6.8 Scope knowledge-base retrieval to the resolved project
- [ ] 6.9 Implement project membership
- [ ] 6.10 Implement roles and access control
- [ ] 6.11 Add tenant-isolation and authorization tests

**Deliverables:** Project management, trusted project resolver, project context, scoped integrations/tools/RAG, memberships, roles, isolation tests.
**Completion criteria:** At least two projects with different stores, product data and policies. A user in one project cannot access another project's data, and a customer widget always uses its validated project context. Isolation is enforced by backend/database logic, not merely by AI instructions.

### Phase 7 - Dashboard and Project Management
**Goal:** The management interface for business owners and staff.

Sections: Overview, Projects, Integrations, Knowledge Base, Conversations, AI Configuration, Team and Roles, Usage and Analytics (basic).

- [ ] 7.1 Build dashboard authentication UI and flows
- [ ] 7.2 Create dashboard layout/navigation
- [ ] 7.3 Build project list and project creation
- [ ] 7.4 Build project settings and editing
- [ ] 7.5 Implement authorized project switching
- [ ] 7.6 Add integration management UI
- [ ] 7.7 Add knowledge-base management UI
- [ ] 7.8 Add conversation history and review UI
- [ ] 7.9 Add chatbot/agent configuration UI
- [ ] 7.10 Add team management and role controls
- [ ] 7.11 Add basic usage/analytics views

**Deliverables:** Dashboard for managing projects, connections, documents, conversations, settings and team access.
**Completion criteria:** An authorized owner/admin can manage their project and chatbot without editing database records directly.

### Phase 8 - Embeddable Chatbot Widget
**Goal:** A business can install the chatbot on its own website.

- [ ] 8.1 Build the widget UI and interaction states
- [ ] 8.2 Implement widget initialization
- [ ] 8.3 Pass the public project/widget identifier
- [ ] 8.4 Connect the widget to the chat API
- [ ] 8.5 Persist and restore customer sessions/conversations appropriately
- [ ] 8.6 Display product results/cards when available
- [ ] 8.7 Support responsive desktop/mobile layouts
- [ ] 8.8 Handle network and server errors
- [ ] 8.9 Generate installation instructions/snippet
- [ ] 8.10 Test on separate demo websites and domains

Example snippet (illustrative; final URL and attributes defined during implementation):
`<script src="https://chat.example.com/widget.js" data-project="PUBLIC_PROJECT_ID"></script>`

**Deliverables:** Installable widget, session handling, project association, product presentation, installation instructions.
**Completion criteria:** Two demo sites install the widget and reliably get responses for their own project context. Public IDs are not secrets; origin/session validation, rate limits and backend project resolution are implemented.

### Phase 9 - Additional Platforms and Commerce Actions
**Goal:** Expand beyond Shopify and introduce carefully controlled customer actions.

Part A - Platform integrations
- [ ] 9.1 Define and stabilize the common commerce adapter interface
- [ ] 9.2 Research and implement Magento/Adobe Commerce adapter
- [ ] 9.3 Research and implement BigCommerce adapter
- [ ] 9.4 Build capability mapping for platform differences
- [ ] 9.5 Test adapters against their respective stores/APIs

Part B - Additional tools (as supported by platform)
- [ ] 9.6 Order status lookup
- [ ] 9.7 Shipment/tracking lookup
- [ ] 9.8 Cart retrieval and cart modification
- [ ] 9.9 Return eligibility checks
- [ ] 9.10 Support escalation

Part C - Sensitive actions and safeguards
- [ ] 9.11 Identify and verify the relevant customer/order
- [ ] 9.12 Check permissions and eligibility server-side
- [ ] 9.13 Explain the action and ask for confirmation when required
- [ ] 9.14 Revalidate before execution
- [ ] 9.15 Execute with safe retries/idempotency where possible
- [ ] 9.16 Verify the outcome and report it accurately

**Deliverables:** Additional adapters, capability-aware tools, order/cart workflows, safeguards for sensitive actions.
**Completion criteria:** Supported actions work on integrated platforms, platform differences are handled, and sensitive actions cannot be performed without the required checks/approval.

### Phase 10 - Production Readiness and Launch
**Goal:** Prepare the platform for secure, reliable real-world use.

- [ ] 10.1 Deploy frontend
- [ ] 10.2 Deploy backend
- [ ] 10.3 Provision and configure production database
- [ ] 10.4 Configure secrets securely
- [ ] 10.5 Configure domain and HTTPS
- [ ] 10.6 Set up monitoring and health checks
- [ ] 10.7 Set up error tracking and structured logs
- [ ] 10.8 Implement rate limits and abuse protection
- [ ] 10.9 Review authentication, authorization and access policies
- [ ] 10.10 Run tenant-isolation and security tests
- [ ] 10.11 Test failure/recovery scenarios
- [ ] 10.12 Test performance and load
- [ ] 10.13 Configure database backups and recovery procedure
- [ ] 10.14 Run AI quality/safety evaluations
- [ ] 10.15 Prepare deployment, support and launch documentation

**Deliverables:** Production deployment, monitoring, backups, security review, evaluation results, launch checklist.
**Completion criteria:** Critical functional, integration, security, tenant-isolation, recovery and AI evaluations pass; the system is ready for controlled onboarding.

## 4. Cross-Phase Requirements

- **Security:** authentication, authorization, project scope, secure credentials, input validation, safe tool execution.
- **Project isolation:** every project-owned record and operation uses trusted project scope.
- **Testing:** unit, integration, regression, tenant-isolation and AI behaviour tests as appropriate.
- **AI quality:** intent, tool choice, tool parameters, retrieval quality, groundedness, refusals, latency, cost.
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
| 2 | Basic AI Chatbot | Done (2026-12-01); task 2.1 completed 2026-12-02 | Chat and persisted history work (verified with the fake AI) |
| 3 | Central AI Agent and Tool System | Done (2026-12-02); committed and pushed | Agent can safely select and execute tools |
| 4 | Shopify Integration | In progress | Real store product data retrieved accurately |
| 5 | Knowledge Base and RAG | Not started | Project documents retrieved and used with sources |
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
- `CHANGELOG.md` - important changes over time

## 9. MVP Boundary

Foundation and basic chatbot; a central agent with a small set of tools; one Shopify test-store integration; product search/details and availability where supported; project knowledge-base upload and retrieval; project isolation; a basic dashboard; an embeddable widget for testing on a website.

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
| Development becomes hard to follow | Small tasks, acceptance criteria, tests, documentation, checkpoints |

## 11. Definition of Done

A phase is complete only when: all planned tasks are completed or formally deferred with a reason; the completion criteria are verified; relevant tests pass; no known critical issue remains; documentation is updated; changes are reviewed and committed; the master progress tracker is updated.

## 12. Final Project Vision

A business connects its store, configures its AI assistant, uploads its own knowledge and installs a chatbot widget. The central AI assistant understands customer requests, retrieves accurate store and policy information, and uses approved tools to perform supported tasks. Multiple businesses use the same platform while their integrations, data, settings, conversations, permissions and actions remain securely separated.
