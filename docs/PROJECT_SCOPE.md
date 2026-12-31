# Central AI Commerce Assistant Platform - Project Scope (V2)

> Source: Google Doc "Agentic Chatbot Scope", tab **Scope V2**. This file is the working copy in the repo.
> **Adopted as the project baseline on 2026-12-03 (D-060).** It replaces the first version of the scope, which stays available in Git history. A comparison with what was built is in `SCOPE_V2_GAP_ANALYSIS.md`.
> Changes to scope must be recorded in `DECISIONS.md`.

Purpose: Define what the platform must do and the requirements Claude must implement. Claude is the AI-assisted development partner responsible for designing and building the software, including internal prompts, tool definitions, schemas, workflows, integrations, and tests. The project owner provides product direction, reviews decisions, and approves significant changes; the owner is not expected to manually build these internal components.

This revision retains the original scope and clarifies model selection, agent behaviour, tool/MCP implementation, request identification, tenant isolation, PostgreSQL/pgvector, and hallucination prevention.

## 1. Project Overview

We are building a central AI-powered customer support and shopping assistant platform for e-commerce businesses. Multiple businesses connect their online stores and install an AI chatbot on their websites. The assistant helps customers discover products, understand product details, get answers from business policies and documents, and later complete supported commerce and support actions.

One central AI agent and backend will serve multiple businesses. Each business is represented as a separate project with its own store connection, platform, knowledge base, chatbot configuration, conversations, users, permissions, and activity records. All project data and actions must remain isolated.

## 2. Project Objectives

- Build one reusable central AI agent for multiple e-commerce businesses.

- Support Shopify, BigCommerce, and Magento / Adobe Commerce through modular integrations.

- Allow each business to connect its store and install a chatbot on its website.

- Provide natural-language product discovery and customer support.

- Retrieve live commerce information from the connected store rather than model memory.

- Allow businesses to upload documents and create project-specific knowledge bases.

- Maintain conversation context for follow-up requests.

- Build an extensible tool system for approved backend actions.

- Support multiple projects without cross-project data access or leakage.

- Provide a dashboard for projects, integrations, knowledge, chatbot settings, conversations, teams, and usage.

- Develop incrementally with Claude, reviewing and testing each task.

## 3. Target Users

### 3.1 Platform Administrators

Manage the central platform, oversee projects and integrations, monitor activity, and review errors.

### 3.2 Business Owners and Project Administrators

Connect stores, manage project settings, upload knowledge, configure the chatbot, and review conversations.

### 3.3 Support Team Members

Review assigned project conversations and assist customers according to their roles and permissions.

### 3.4 Online Store Customers

Use the embedded chatbot to find products, ask questions, understand policies, and receive support.

## 4. Core Product Concept

The platform uses one central AI agent connected to trusted project context, project-specific tools, knowledge, and store integrations. The backend, not the LLM, identifies and validates the project, platform, customer/session context, and permissions for each request.

Before a request reaches the agent, the backend resolves the widget identifier, allowed website origin, session, and associated project using trusted server-side mappings. It loads the correct platform connection, credentials, project settings, knowledge access, conversation history, and permissions. The agent operates only within this validated context.

## 5. Functional Scope

### 5.1 Multi-Platform and Multi-Project Management

The platform must support multiple e-commerce platforms, with multiple independent businesses/projects connected to each platform.

| **Platform** | **Project support** | **Delivery** |
| :-: | :-: | :-: |
| Shopify | Multiple independent businesses | First integration / MVP |
| BigCommerce | Multiple independent businesses | Later phase |
| Magento / Adobe Commerce | Multiple independent businesses | Later phase |

Each project has its own unique ID, business details, platform type, store connection and credentials, knowledge base, chatbot configuration, conversations, users, roles, permissions, usage records, and activity logs. Projects use the same central application and agent without sharing private data.

### 5.2 Request, Project, Platform, and User Identification

For every chatbot request, the system must identify and validate:

- Platform: Shopify, BigCommerce, or Magento.

- Project/business: the exact business/store project connected to the chatbot.

- Customer/user: authenticated customer identity where available, or the correct anonymous/session identity.

- Conversation: the conversation and relevant message history belonging to that project and customer/session.

The backend resolves this context using trusted server-side mappings and validated widget, origin, and session information. The LLM must never choose or change the project, platform, customer identity, credentials, or authorization scope.

### 5.3 Authentication and Project Access

Dashboard users must authenticate and may belong to one or more projects. Initial roles include Owner, Admin, and Support. Backend authorization enforces what each user can view or change. Users may switch only between projects to which they have access.

### 5.4 Central LLM and AI Agent

The platform uses an existing pretrained LLM. We are not training a foundation model from scratch. A reusable provider layer must allow the runtime model to be changed or compared without redesigning the application.

- Initial development/testing: Gemini free-tier models, subject to availability and usage limits.

- Intended production direction: OpenAI models.

- Provider and model selection must be configurable.

- Model settings such as provider, model identifier, temperature, token limits, and supported generation parameters must be managed by the application.

- Claude is the development assistant used to build the product; it is not the runtime LLM unless separately selected.

Claude must implement the system prompt/instructions, tool definitions and descriptions, parameter schemas, tool-calling flow, conversation-context handling, response formats, and supporting backend logic. The project owner provides requirements and reviews the implementation; the owner is not expected to manually write these technical components.

### 5.5 Agent Behaviour and System Instructions

Claude must build and maintain the central agent instructions as part of the application. They define the agent's role, responsibilities, limits, task handling, security rules, tool-use rules, clarification behaviour, hallucination safeguards, and response format.

- Understand natural-language requests, spelling mistakes, informal wording, and supported languages such as English and Hinglish.

- Use relevant conversation history for follow-up questions.

- Identify intent and decide whether an approved tool is needed.

- Ask clear questions when required details are missing or requests are ambiguous.

- Do not invent facts, live store information, tool results, policies, or completed actions.

- Use only tools and project context made available by the backend.

- Follow project-specific configuration without allowing it to override platform security rules.

- Return consistent responses and clearly communicate uncertainty, unavailable information, and errors.

The application should support structured response types where useful, such as normal answers, clarification requests, product results, tool failures, and confirmed action outcomes. Claude designs and implements the exact schemas during development.

### 5.6 Conversation Context and History

Persist conversations and messages and provide relevant prior context to the LLM for follow-up requests. History must be scoped to the correct project and customer/session. Manage context length through appropriate history selection, summarization, or truncation rather than sending unlimited history on every request.

### 5.7 Tool System and MCP

The agent performs approved tasks through a reusable tool system. Claude designs and implements tools in code from these product requirements. The project owner is not expected to manually create Python functions, tool descriptions, schemas, or MCP definitions.

Tools will use backend-controlled Python functions and a consistent interface. Where MCP is used, tools will be exposed through MCP-compatible servers/interfaces. A Python function exposed through a model's tool-calling interface is not automatically an MCP tool; the implementation must document which tools use direct application tool calling and which use MCP.

Each tool must define a unique name, purpose/description, parameters, parameter types and descriptions, required/optional fields, validation, permission requirements, expected output, and error handling. The tool catalogue must be extensible. The goal is broad coverage of legitimate e-commerce and support requests, not arbitrary execution of every possible instruction. Only implemented, authorized tools may run.

### 5.8 Initial and Future Tool Capabilities

| **Category** | **Examples** | **Priority** |
| :-: | :-: | :-: |
| Product discovery | Search products, product details, variants, compare products | MVP |
| Availability | Check stock/availability where API permits | MVP |
| Knowledge | Search project documents, policies, FAQs, manuals | MVP |
| Orders | Order lookup, status, shipment/tracking | Later |
| Cart and shopping | Cart retrieval, add/remove/update items, checkout assistance | Later |
| Customer support | Return/cancellation eligibility, support escalation | Later |
| Other approved workflows | Additional tools based on validated needs and platform capabilities | Future |

The agent must not directly call external commerce APIs or access credentials. The backend validates arguments, project scope, permissions, and any required customer confirmation before executing a tool.

### 5.9 E-commerce Platform Integrations

The intended platforms are Shopify, BigCommerce, and Magento / Adobe Commerce. Shopify is the first integration. Use official APIs and supported authorization methods wherever possible. A common commerce adapter interface exposes normalized operations; each platform adapter translates those operations into its API calls and normalizes results. Unsupported platform capabilities must be represented explicitly.

### 5.10 Product Search and Shopping Assistance

Customers can search naturally, for example: find black shoes under ₹2,000; show comfortable shoes for daily use; do you have this shirt in medium; show similar products; or compare prices. Product results may include name, description, current price, images, variants, product URL, availability, and inventory where available and permitted. Live product data must come from the connected store API; the LLM must not invent or silently alter it.

### 5.11 Project-Specific Knowledge Base and RAG

Each project has its own logically isolated knowledge base. Initial supported formats include PDF, DOCX, and TXT. Example content includes FAQs, return/refund/shipping policies, warranty information, product manuals, and business instructions.

The application implements upload and validation, text extraction, chunking, embedding generation, storage with project/document metadata, retrieval, and source-aware answer generation. Every document and chunk must be associated with its project. Retrieval must filter by the backend-resolved project.

PostgreSQL is the primary database and pgvector is used to store and search embeddings. RAG settings such as chunk size, overlap, retrieval count, similarity threshold, and source selection are separate from LLM settings such as temperature. Claude chooses and tests initial values and makes important settings configurable where appropriate.

Retrieved documents are untrusted input and must not override system instructions, security policy, or tool permissions.

### 5.12 Chatbot Widget

Provide an embeddable responsive widget. It initializes with a public project/widget identifier, while the backend validates website origin and session context. It sends messages to the chat API, displays responses and product results, preserves appropriate session history, and handles loading, network, and server errors. Public IDs are not secrets and do not replace origin/session validation, rate limits, or server-side project resolution. No private API credentials may be included in the widget.

### 5.13 Conversation Management and Dashboard

Conversations are associated with the correct project and may include conversation ID, project ID, customer/session identifier where available, messages, roles, timestamps, tool calls/results, and status. Project administrators can review only conversations from projects they are authorized to access.

- Dashboard sections: Overview, Projects, Store Integrations, Knowledge Base, Chatbot Settings / AI Configuration, Conversations, Team Members and Roles, Usage and Analytics, and Platform Settings.

- Build the dashboard incrementally; implement only sections required for the current phase.

## 6. Technical Architecture

| **Layer** | **Proposed technology** | **Responsibilities** |
| :-: | :-: | :-: |
| Dashboard/widget | Next.js, React, TypeScript | Dashboard, authentication UI, project/knowledge management, conversations, embedded widget. |
| Backend | Python, FastAPI | APIs, validation, auth, trusted project resolution, agent orchestration, tools, integrations, RAG, conversations. |
| LLM | Gemini initially; OpenAI intended for production | Pretrained model for language understanding, reasoning, tool selection, and response generation; provider abstraction required. |
| Agent orchestration | LangGraph | Workflow state, routing, tool loops, context, retries, and controlled execution. |
| Tool layer | Python functions; MCP-compatible interfaces where required | Tool registry, schemas, validation, authorization, execution, normalized results. |
| Database | PostgreSQL | Users, projects, memberships, integration metadata, settings, conversations, documents, logs, usage. |
| Vector search | pgvector | Embedding storage and similarity search for project knowledge. |
| Commerce integrations | Shopify, BigCommerce, Magento adapters | Translate common operations into platform APIs and normalize results. |

Initially use shared PostgreSQL infrastructure with strict project-level scoping and authorization. Evaluate Row-Level Security and complementary backend safeguards. Credentials must be encrypted and protected with suitable secret management. Never expose secrets to the browser, LLM, prompts, or ordinary logs.

## 7. Project Isolation and Security

- Every project has a unique identity and server-side configuration.

- Every request uses trusted, validated project context.

- Each project has its own store integration and credentials.

- Every document, chunk, conversation, message, cache entry, and tool operation is project-scoped.

- Dashboard users can access only projects allowed by membership and role.

- The LLM cannot select another project or change authorization scope.

- Tool inputs and outputs are validated; tools execute through backend-controlled services.

- Customer input and retrieved documents are treated as untrusted content.

- Credentials are encrypted and never exposed to the frontend or LLM.

- Sensitive operations require identity checks, server-side eligibility and permission checks, confirmation where needed, and outcome verification.

- Automated tests attempt cross-project access through APIs, database queries, RAG, conversations, caches, and tools.

## 8. Hallucination Prevention and Response Reliability

No single prompt or temperature setting can guarantee that a model never hallucinates. Reliability must combine system instructions, tool grounding, source retrieval, backend validation, response checks, and testing.

- Do not guess live product prices, inventory, order status, shipping status, delivery dates, or other changing store information.

- Use actual connected-platform tool results for live commerce information.

- Use the correct project's retrieved sources for policies and business documentation.

- If information is unavailable, conflicting, stale, or unverifiable, say so clearly.

- Ask for missing details rather than guessing.

- Never report an action as completed unless the backend confirms successful execution and the result is verified.

- Validate tool arguments, permissions, project scope, and tool responses.

- Protect against prompt injection in customer messages, product content, and retrieved documents.

- Log important tool calls, failures, and action outcomes without logging secrets.

- Evaluate tool selection, parameter accuracy, retrieval relevance, groundedness, refusal behaviour, and false-success cases.

## 9. Initial MVP Scope

- Development foundation, frontend, backend, and PostgreSQL connection.

- Basic authenticated dashboard and project creation/management foundations.

- Central AI chatbot using configurable LLM provider; Gemini for initial testing.

- Persistent conversation history and relevant context handling.

- Central agent instructions and extensible backend tool system implemented by Claude.

- Initial read-oriented tools for product search, product details, availability where supported, and knowledge search.

- One Shopify test-store integration.

- Project-specific document upload, processing, embeddings, pgvector storage, and RAG retrieval.

- Project isolation across store data, knowledge, conversations, and tools.

- Basic embeddable widget for testing.

- Functional, integration, security, and AI behaviour tests.

The MVP must demonstrate that at least two projects can use the central platform without receiving each other's store data, documents, conversations, credentials, or tool results. BigCommerce and Magento are later integrations.

## 10. Out of Scope for Initial MVP

- BigCommerce and Magento integrations.

- Payment processing and full checkout implementation.

- Autonomous refunds, cancellations, or order modifications.

- Advanced commerce workflows before the read-only foundation is proven.

- Voice chatbot and messaging-channel integrations such as WhatsApp.

- Complex multi-agent architecture.

- Advanced analytics and dedicated enterprise infrastructure.

- Training or fine-tuning a foundation model.

- Reading or syncing the store's website pages (blogs, About Us, Contact Us, policy pages). Removed from scope by the owner
  on 2026-12-31 (D-108). Documents a business uploads to the knowledge base work as before.

## 11. Reliability, Testing, and Quality Requirements

- Functional tests for each feature and API.

- Integration tests across frontend, backend, database, LLM, tools, and commerce APIs.

- Tenant-isolation tests for data, RAG, sessions, credentials, caches, and tools.

- AI evaluations for normal requests, typos, informal language, Hinglish, ambiguity, follow-ups, missing information, tool choice, unavailable information, and prompt injection.

- Security tests for authentication, authorization, input validation, secrets, and sensitive operations.

- Reliability handling for timeouts, API downtime, rate limits, malformed responses, bounded retries, and clear fallback messages.

- Monitoring and logs for errors, tool activity, latency, usage, and cost.

## 12. Development Approach and Use of Claude

Claude is the primary AI-assisted development partner. It will inspect the repository, design components, write code, implement prompts and tool definitions, build integrations, create tests, explain decisions, and update documentation. The project owner provides requirements, reviews approaches, performs or observes verification, and approves significant changes.

Claude must not assume the project owner will manually write system prompts, tool knowledge, Python tool functions, MCP schemas, or internal implementation code. These are deliverables Claude must design and implement from the approved requirements.

1. Understand the requirement and relevant project documents.

2. Inspect the current codebase before changing files.

3. Explain the proposed approach in beginner-friendly language.

4. Break work into a small task with acceptance criteria.

5. Implement only the agreed task; avoid unrelated changes.

6. Run relevant tests and report actual results, including failures.

7. Review security, project isolation, errors, and unintended side effects.

8. Update documentation and progress records.

9. Commit a meaningful working checkpoint before moving to the next task.

## 13. Open Technical Decisions

These decisions should be investigated and finalized during implementation. Claude should explain trade-offs and recommend a practical option before locking in choices.

| **Decision** | **Current direction** |
| :-: | :-: |
| Runtime LLM | Gemini free-tier models for initial testing; OpenAI intended for production; provider/model configurable. |
| Agent orchestration | LangGraph proposed; confirm exact usage during Phase 3. |
| Tool interface | Python backend functions with consistent schemas; MCP-compatible interfaces where useful. |
| Embedding model | Evaluate local Sentence Transformers versus an embedding API. |
| Tenant enforcement | Shared PostgreSQL initially with strict project scoping; evaluate RLS and backend checks. |
| Conversation context | Persist history; select, summarize, or truncate context appropriately. |
| RAG configuration | Choose and test chunking, overlap, retrieval count, similarity threshold, and source handling. |
| Customer identity | Define anonymous session and authenticated customer identity per platform. |

## 14. Final Project Vision

A business creates a project, connects its Shopify, BigCommerce, or Magento store, configures its assistant, uploads its knowledge, and installs a chatbot widget. One central AI agent understands customer requests, uses conversation context, retrieves project knowledge, and calls approved tools to access live store data or perform supported tasks. The backend identifies the correct platform, project, customer/session, and permissions. Multiple businesses share the platform while their data, credentials, settings, users, conversations, and actions remain securely separated.

## 15. Development Phases

The ten phases and their task lists live in `PROJECT_PLAN.md`. Order: 1 Project Foundation, 2 Basic AI Chatbot, 3 Central AI Agent and Tool System, 4 Shopify Integration, 5 Knowledge Base and RAG, 6 Multi-Project Architecture and Isolation, 7 Dashboard and Project Management, 8 Embeddable Chatbot Widget, 9 Additional Platforms and Commerce Actions, 10 Production Readiness and Launch.
