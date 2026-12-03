# Scope V2 gap analysis

Written 2026-12-03. Compares the Google Doc "Agentic Chatbot Scope" (tabs **Scope V2** and **Tab 4**, the
Project Planning Document version 2.0) with what is built in this repository after Phases 1 to 5.

**What was read:** all of the Scope V2 tab and all of Tab 4. **Not read:** the older "Scope" and "Project
Planning" tabs of that document (the repo's `PROJECT_SCOPE.md` and `PROJECT_PLAN.md` are working copies of
them). Status words: **BUILT** (works and is tested), **PARTIAL** (some of it exists), **MISSING** (not
started and not scheduled for a later phase), **LATER** (belongs to a later phase and is not due yet).
Every "built" claim was checked in the code, not taken from memory.

> **Status (2026-12-03):** V2 was adopted as the baseline (D-060). The tasks in section 5 are now in `PROJECT_PLAN.md` marked "(V2)": 2.11, 2.12, 3.11 to 3.15, 4.12, 5.13, 6.12 to 6.16, 7.12 to 7.14, 8.11, 8.12 and 10.16. Open questions D-061 to D-064 cover the decisions that need the owner.

## 1. What V2 adds or sharpens compared with the old scope

1. A backend that identifies the **platform, project, customer/session and conversation** for every request
   from trusted server-side data (section 5.2); the LLM never chooses any of them.
2. A reusable **LLM provider layer** with managed model settings (provider, model, temperature, token
   limits); Gemini now, OpenAI for production; Claude is only the development assistant.
3. Agent instructions as a deliverable, with **structured response types** (answer, clarification, product
   results, tool failure, confirmed action outcome).
4. **Context management** (select, summarise or truncate history), not unlimited history.
5. A **tool system with MCP clarity**: each tool fully specified (name, parameters, validation, permissions,
   output, errors) and the documentation must say which tools use direct tool calling and which use MCP.
6. Multiple independent businesses **per platform**, with unsupported platform capabilities represented
   explicitly.
7. RAG settings separate from LLM settings, and an **embedding model evaluation** (local Sentence
   Transformers versus an API).
8. Widget rules: public id plus origin and session validation, rate limits, product results shown.
9. A new section on **hallucination prevention**: response checks, stale or conflicting information,
   never reporting an action as done unless verified.
10. Isolation tests must also cover **caches and sessions**; monitoring must cover latency, usage and cost.
11. Plan V2 also fixes the Phase 8 and 9 ordering question (D-005): Phase 8 is the widget, Phase 9 is the
    other platforms and commerce actions, which is what `PROJECT_PLAN.md` already uses.

## 2. Status of every V2 requirement

### A. Projects, identification, access

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| A1 | Many independent businesses per platform, each with its own store connection | BUILT | `store_connections`: one store per project, one project per shop (Shopify only so far) |
| A2 | Project record with business details, platform type, settings, chatbot configuration | PARTIAL | `projects` holds only `id`, `name`, `created_at` |
| A3 | Platform identified per request | PARTIAL | `store_connections.platform` exists (only `shopify` allowed); nothing resolves it per request |
| A4 | Trusted project resolution from widget id, origin and session | MISSING | `get_current_project_id()` returns the Default project every time |
| A5 | Customer and anonymous-session identity; conversations tied to them | MISSING | No session or customer columns; whoever knows a conversation id can read it within the project. V2 lists "customer identity" as an open decision |
| A6 | Conversation and messages scoped to the project | BUILT | Composite foreign keys in the database |
| A7 | Public widget identifier per project | MISSING | Plan task 6.4 |
| A8 | Dashboard authentication, memberships, roles (Owner, Admin, Support), project switching | LATER | Phases 6 and 7; nothing exists yet |

### B. LLM and agent

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| B1 | Provider layer; Gemini now, OpenAI later, selectable | BUILT | `AI_PROVIDER` = fake, openai or gemini. The OpenAI path has only been tested with a fake client, never with a real OpenAI key |
| B2 | App-managed model settings: provider, model, temperature, token limits, other parameters | BUILT | Done 2026-12-03 (D-067): provider, model, max output tokens, reasoning effort, timeout, `AI_TEMPERATURE` and `AI_TOP_P`, sent only when set and supported by the model. Global for now; per-project settings come with 6.3 and 7.12 |
| B3 | Change or compare models without redesign | PARTIAL | Works by editing `.env`; the evaluation runner shows one model at a time |
| B4 | System instructions: role, limits, clarification, safety, tool rules, language | BUILT | `app/agent/prompts.py`, evaluated (23 of 24, then fixed) |
| B5 | Project-specific configuration that cannot override platform security rules | PARTIAL | Only the store name is a per-project placeholder |
| B6 | Structured response types | BUILT | Done 2026-12-03 (D-071): the backend classifies each reply (answer, clarification, product results, tool failure, notice; action outcome reserved) and attaches product cards built from real tool results; shown as cards in the chat page |
| B7 | Conversation context with selection or summarising | BUILT | Done 2026-12-03 (D-067): the latest 20 messages, also cut to a 12000-character budget, newest first. Summarising is optional and not built (D-064) |
| B8 | Intent, clarification, typos, English and Hinglish | BUILT | Evaluation sets (37 fake-store, 24 real-store); Hinglish still slips to English about 1 time in 3 |

### C. Tools and MCP

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| C1 | Tool registry with schemas, validation, permissions, errors, extensible catalogue | BUILT | 4 tools, 5 executor gates, per-project permissions, results size-limited |
| C2 | Document which tools use direct calling and which MCP; MCP-compatible interfaces where useful | BUILT | Decided 2026-12-03 (D-065): all four tools are direct calls, none uses MCP, documented in `ARCHITECTURE.md`; tool definitions are MCP-shaped and guarded by `tests/test_tool_mcp_shape.py` |
| C3 | Product search, details and variants | BUILT | Verified live on the Shopify test store |
| C4 | **Compare products** (listed as MVP in V2) and similar products | PARTIAL | Compare is built (2026-12-03, D-070: `compare_products`, price comparison worked out by the tool; live check pending the daily AI quota). Similar products is not built |
| C5 | Availability / inventory | BUILT | `check_inventory`, exact numbers hidden unless allowed |
| C6 | Knowledge search | BUILT | `search_knowledge` over uploaded documents |
| C7 | Unsupported platform capabilities represented explicitly | BUILT | Done 2026-12-03 (D-069): adapters declare a `Capability` set, tools check it, the `unsupported` error says so plainly |
| C8 | Backend validates arguments; the AI never calls external APIs or sees credentials | BUILT | Executor gates, trusted `ToolContext`, tests |
| C9 | Orders, tracking, cart, return and cancellation checks, support escalation | LATER | Phase 9 |

### D. Integrations

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| D1 | Shopify as first integration, official API | BUILT | Storefront API, read-only, live evaluation passed |
| D2 | Store connection and authorization flow | LATER | Deferred to Phase 7 (D-049); today a store is connected with `scripts/connect_store` |
| D3 | BigCommerce and Magento | LATER | Phase 9 |
| D4 | Product data including images, shown to customers | BUILT | Image URLs are fetched and shown in the chat page's product cards (D-071); the full widget is Phase 8 |

### E. Knowledge base and RAG

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| E1 | Upload, validation, extraction, chunking, embeddings, pgvector, project-filtered retrieval | BUILT | Phase 5; live-verified with real embeddings |
| E2 | Retrieved documents treated as untrusted | BUILT | Tool note, prompt rule, tests with hostile text |
| E3 | RAG settings separate from LLM settings and configurable | PARTIAL | `KNOWLEDGE_*` settings, global through `.env`, not per project |
| E4 | Embedding model evaluated: local Sentence Transformers versus an API | PARTIAL | `gemini-embedding-001` chosen with your approval (D-057). The local option was not evaluated or compared |
| E5 | Scanned, unreadable and unsupported documents handled | PARTIAL | Refused with clear messages; there is no OCR for scanned PDFs |
| E6 | Upload permissions | LATER | Endpoints are development-only until login (Phase 7) |
| E7 | Source-aware answers | PARTIAL | Pieces carry "Document > Heading", but the model names the source only some of the time |

### F. Widget and dashboard

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| F1 | Embeddable widget: public id, origin and session validation, product results, error states, no secrets | LATER | Phase 8. A plain test chat page (`/chat`) exists and is not the widget |
| F2 | Dashboard sections (Overview, Projects, Integrations, Knowledge, Conversations, AI Configuration, Team, Usage) | LATER | Phase 7. Only a development knowledge page and a status page exist |
| F3 | Conversation review by authorised project admins | LATER | Phase 7 |

### G. Isolation and security

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| G1 | Every document, chunk, conversation, message, tool call and store connection is project-scoped | BUILT | `project_id` plus composite foreign keys; tested |
| G2 | Database-level protection; Row-Level Security evaluated | MISSING | Decision D-011 is still open; only the composite foreign keys protect at database level |
| G3 | Credentials encrypted, never reaching the browser or the LLM | BUILT | Fernet-encrypted tokens bound to project and shop; production secret management is Phase 10 |
| G4 | Automated cross-project tests through APIs, database queries, RAG, conversations, caches and tools | PARTIAL | Covered for knowledge (API, search, delete), store connections and conversations. No cache layer exists yet, and there is no end-to-end test with two real projects through the chat |
| G5 | Sensitive operations: identity checks, confirmation, outcome verification | LATER | No sensitive operations exist yet (Phase 9) |
| G6 | Rate limits and abuse protection of our own | MISSING | Only the upstream limits (Gemini, Shopify) are handled; nothing limits a caller of our API |
| G7 | Prompt-injection protection | BUILT | Prompt, tool notes, tests and evaluation cases |

### H. Hallucination prevention and reliability

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| H1 | Live data only from tool results; policies only from the project's sources | BUILT | Prompt, tool notes and evaluations; prices and links were never invented in the live runs |
| H2 | **Runtime response checks** before an answer is sent | BUILT | Done 2026-12-03 (D-068): prices, currencies and links are checked against the tool results and earlier answers; one correction, then a safe message |
| H3 | Say so when information is unavailable, conflicting or stale | PARTIAL | Unavailable is handled; nothing detects conflicts or stale data |
| H4 | Never report an action as done unless verified | LATER | No actions exist yet |
| H5 | Log tool calls, failures and outcomes without secrets | BUILT | `tool_calls` table (tool, arguments, result, status, error code, duration) |
| H6 | Evaluate tool choice, parameter accuracy, retrieval relevance, groundedness, refusals, false success | PARTIAL | Tool choice, groundedness and refusals covered; retrieval relevance only measured by hand (no formal cases); false success not applicable yet |
| H7 | Timeouts, API downtime, rate limits, malformed responses, bounded retries, fallback messages | BUILT | AI and tool timeouts, one retry for the AI and for Shopify, safe 500 (D-058) |
| H8 | Monitoring of errors, tool activity, latency, usage and cost | BUILT | Logs and tool durations; since 2026-12-03 (D-072) a `usage_records` row per reply with AI requests, tokens, tools, latency and an optional cost estimate, and per-project totals. A dashboard to look at them is Phase 7 |

### I. Documents

| # | V2 requirement | Status | What exists / what is missing |
|---|---|---|---|
| I1 | `SECURITY.md` and `DATABASE_DESIGN.md` in the supporting documents | BUILT | Written 2026-12-03 (task 6.16) |

## 3. Phases we call "done" that V2 reopens

| Phase | V2 item still open |
|---|---|
| 2 (basic chatbot) | ~~Task 9: context-window management (B7)~~ done 2026-12-03, D-067 |
| 3 (agent and tools) | ~~Task 8: direct tool calling versus MCP (C2)~~ done (D-065); ~~structured response types (B6)~~ done (D-071) |
| 4 (Shopify) | Task 3: store connection and authorisation flow, already deferred to Phase 7 (D2) |  Capability flags (4.12): done 2026-12-03, D-069.
| 5 (knowledge base) | Task 7: evaluate local embeddings versus an API (E4) |

## 4. Count

Of the 55 requirements above: **BUILT 28**, **PARTIAL 12**, **MISSING 5**, **LATER 10** (counted from the
tables by script, updated 2026-12-03 after D-065 to D-072).

The 5 MISSING items left (2026-12-03) are all in or before Phase 6, or about rate limits:
- Needed for Phase 6 (multi-project): A4 trusted project resolution, A5 customer and session identity,
  A7 public widget id, G2 Row-Level Security decision.
- G6 our own rate limits and abuse protection (needed by the widget and production, tasks 8.11 and 10.8).
The small independent agent work is finished (C2, B2, B7, B6, C7, H2, H8, I1, and compare products in C4); the
only small item left is 5.13 the embedding evaluation (needs the owner's approval of downloads).

## 5. Recommended order

**A. Small, independent items we can do before or alongside Phase 6** (no new login or dashboard needed):

1. ~~Decide MCP versus direct tool calling and write it down (C2).~~ Done 2026-12-03 (D-065).
2. ~~Add app-managed model settings, including temperature (B2).~~ Done 2026-12-03 (D-067).
3. ~~Add context management (B7).~~ Done 2026-12-03 (D-067), by size budget; summarising stays optional.
4. ~~Add a runtime groundedness check on prices and links (H2).~~ Done 2026-12-03 (D-068).
5. ~~Add capability flags to the commerce adapter (C7).~~ Done 2026-12-03 (D-069).
6. ~~Record model tokens, latency and cost per reply, in a usage table (H8).~~ Done 2026-12-03 (D-072).
7. ~~Add structured response kinds (B6) and a compare-products tool (C4).~~ Done 2026-12-03 (D-070, D-071); similar products is not built.
8. ~~Write `SECURITY.md` and `DATABASE_DESIGN.md` (I1).~~ Done 2026-12-03.
9. Decide the embedding question: accept the API choice and record it, or evaluate a local model (E4).

**B. Fold into the Phase 6 design review** (they need your decisions): the richer project record (A2), trusted
resolver, platform identification and the customer and session identity decision (A3 to A5, A7), memberships
and roles (A8), Row-Level Security (G2), and a cross-project test suite that includes an end-to-end two-project
demo, which V2 names as the MVP proof (G4).

**C. Later phases, no action now:** dashboard, widget, rate limits for production, other platforms, order and
cart tools, sensitive-action safeguards.

## 6. Housekeeping this analysis suggests

- `PROJECT_SCOPE.md` and `PROJECT_PLAN.md` in the repo still follow the old scope. If you approve V2 as the
  new baseline, update both and record it as a new decision (scope changes must be recorded in
  `DECISIONS.md`). Not done yet: it is your call.
- The V2 master progress tracker marks every phase "Not Started"; the repo plan is more accurate (Phases 1 to
  5 done), so do not copy the tracker over.
