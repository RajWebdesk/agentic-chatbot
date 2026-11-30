# Central AI Commerce Assistant Platform - Project Scope

> Source: Google Doc "Agentic Chatbot Scope" (Scope tab). This file is the working copy in the repo.
> Changes to scope must be recorded in `DECISIONS.md`.

## 1. Project Overview

We are building a central AI-powered customer support and shopping assistant platform for e-commerce businesses.

The platform allows multiple businesses to connect their online stores and use an AI chatbot on their websites. The AI helps customers find products, understand product details, answer questions about policies, and eventually perform actions such as checking orders, adding products to carts, and managing customer requests.

Instead of building a separate chatbot for every business, we build one central AI system that serves multiple businesses and projects.

Each business has its own project, store connection, knowledge base, chatbot configuration, conversations, and permissions. The system ensures that information belonging to one business is never exposed to another business.

## 2. Project Objectives

- Build one reusable central AI agent for multiple e-commerce businesses.
- Allow businesses to connect their e-commerce stores.
- Provide customers with an AI-powered shopping and support experience.
- Allow the AI to search products and retrieve accurate information from live store data.
- Allow businesses to upload documents and create project-specific knowledge bases.
- Support multiple projects without mixing data.
- Provide a dashboard to manage projects, integrations, knowledge, chatbot settings, and conversations.
- Build a modular architecture that allows additional e-commerce platforms and capabilities to be added later.

## 3. Target Users

- **A. Platform Administrators** - manage and maintain the central AI platform: projects, system activity, errors, integrations.
- **B. Business Owners and Project Administrators** - connect their store, upload knowledge documents, configure their chatbot, review customer conversations.
- **C. Support Team Members** - assist customers and monitor conversations. Access is limited by assigned project and role.
- **D. Online Store Customers** - visitors of a connected website who use the chatbot to find products, ask questions, understand policies, and get support.

## 4. Core Product Concept

One central AI agent connected to project-specific context, knowledge, tools, and integrations.

The central AI agent does not decide which business's data it can access. The backend identifies the project using the chatbot's project identifier and validated request context. It loads the correct store connection, knowledge base, configuration, conversation history, and permissions before processing the request. The AI operates within this trusted project context.

## 5. Functional Scope

### 5.1 Multi-Project Management
Each project has its own: unique project ID; business name and details; e-commerce platform; store integration and credentials; knowledge base and uploaded documents; chatbot configuration; conversations and message history; users and roles; usage and activity records.

The architecture must support more projects without a separate application or AI agent per project.

### 5.2 User Authentication and Project Access
- Authenticated dashboard users.
- Users may belong to one or multiple projects.
- Roles such as Owner, Admin, Support.
- Permissions enforced by the backend.
- Users can only view or modify projects they have been granted access to.
- Project switching for users with access to multiple projects.

### 5.3 E-commerce Platform Integrations
Intended platforms: Shopify, Magento / Adobe Commerce, BigCommerce.

Use official APIs and supported authorization methods wherever possible. A modular adapter architecture lets the central AI use common tools without knowing each platform's API. **The first integration is Shopify.** Magento and BigCommerce come in later phases.

### 5.4 Central AI Agent
The agent can: understand natural language; handle spelling mistakes and informal messages; use context from previous messages; identify intent; ask clarifying questions; decide whether a tool is needed; call tools with appropriate arguments; interpret tool results; give understandable answers; avoid unsupported claims when information is unavailable.

It is not limited to fixed Q&A patterns. Behaviour is controlled through instructions, tool definitions, project context, workflows, permissions, and validation.

### 5.5 AI Tools
Initial tools: product search; product details retrieval; product availability / inventory checking; knowledge base search.

Later tools: order lookup; cart management; add to cart; checkout assistance; order tracking; order cancellation eligibility; customer support escalation.

The backend validates tool requests and enforces authorization before execution. The AI does not directly execute external operations or access credentials.

### 5.6 Product Search and Shopping Assistance
Customers search in natural language, for example:
- Find black shoes under ₹2,000.
- Show me comfortable shoes for daily use.
- Do you have this shirt in medium?
- Show me products similar to this one.
- Which product is cheaper?

Real product data comes from the connected store: name, description, price, images, variants, product URL, availability, inventory (where permitted). The AI only presents product information supported by the actual store data returned.

### 5.7 Project-Specific Knowledge Base
Each project has its own logically isolated knowledge base.

Upload formats: PDF, DOCX, TXT (other formats later). Content may include FAQs, return/refund/shipping policies, warranty information, product manuals, business-specific instructions.

Processing: extract text, split into chunks, generate embeddings, store with project and document metadata. When a customer asks a question, relevant content from the correct project's knowledge base is retrieved to generate a grounded answer. The AI must not invent policies or use another project's documents.

### 5.8 Retrieval-Augmented Generation (RAG)
1. Customer asks a question.
2. The question is converted into an embedding.
3. The database searches for relevant document chunks.
4. Results are restricted to the correct project.
5. Relevant content is given to the AI.
6. The AI answers using the retrieved information.

Source information should be supported so answers can be traced to documents.

### 5.9 Chatbot Widget
An embeddable widget that is easy to install, identifies the correct project, sends messages to the backend, displays AI responses, supports in-session conversation history, has loading and error states, is clean and responsive on desktop and mobile. **The widget must not contain secret API credentials.**

### 5.10 Conversation Management
Conversations are stored and tied to the correct project. Records may include: conversation ID; project ID; session or customer identifier; messages; message roles; timestamps; tool calls; relevant tool results; conversation status. Project administrators can view conversations from their own projects in the dashboard.

### 5.11 Dashboard
Sections, built gradually: Overview, Projects, Store Integrations, Knowledge Base, Chatbot Settings, Conversations, Team Members, Usage and Analytics, Platform Settings. Only the sections needed for the current phase are implemented.

## 6. Technical Architecture

| Layer | Technology | Responsibilities |
|---|---|---|
| Frontend | Next.js, React, TypeScript | Dashboard UI, authentication interface, project management, knowledge base management, conversation interface, chatbot widget |
| Backend | Python, FastAPI | API endpoints, request validation, project resolution, authentication and authorization, AI agent orchestration, tool execution, integration management, knowledge base processing, conversation management |
| AI and Agent | OpenAI API, LangGraph | Language understanding, intent identification, tool selection, agent workflows, conversation context, response generation. LangGraph is introduced where structured workflows, routing, tool loops, state management and error handling are needed |
| Database | PostgreSQL, pgvector | Users, projects, memberships, integrations, agent configuration, conversations, messages, documents, document chunks, embeddings, logs, usage records |
| Integrations | Platform adapters (Shopify, Magento, BigCommerce) | Translate common agent tool operations into platform API requests and normalize returned data |

Initially, multiple projects share database infrastructure with strict project-level isolation. Row-Level Security and other backend authorization safeguards should be considered.

## 7. Project Isolation and Security

Security and data isolation are fundamental. The system must ensure:

- Every project has a unique identity and its own store integration.
- Every knowledge document and chunk is associated with its project.
- Conversations and messages are project-scoped.
- Tool calls use the correct project integration.
- Users can only access projects they are authorized to use.
- The AI cannot override project boundaries.
- Customer input and retrieved documents are treated as untrusted content.
- Credentials are encrypted and stored securely.
- API keys and access tokens are never exposed to the frontend or the LLM.
- Sensitive operations require backend validation and authorization.
- Requests are validated before external tool execution.

The project identifier is resolved by the backend using trusted configuration and a validated widget/session context. The AI must not be able to choose a different project or access another project's resources.

## 8. Initial MVP Scope

- Basic platform setup; backend and frontend; database connection
- Basic authenticated dashboard
- Project creation and management
- Central AI chatbot and conversation history
- Shopify connection for a test store
- Product search and product details retrieval
- Project-specific knowledge base, document upload and processing
- RAG-based responses
- Basic chatbot widget
- Project-level data isolation
- Basic testing and logging

The MVP should demonstrate that two different projects can use the same central AI system while receiving data only from their own store and knowledge base.

## 9. Development Phases (summary)

> The detailed task lists live in `PROJECT_PLAN.md`. Note: the original Scope doc listed Phase 7 as "Dashboard and Management", Phase 8 as "Additional E-commerce Platforms" and Phase 9 as "Advanced Features". The Project Plan splits these differently (see `DECISIONS.md`, item D-005).

1. Project Foundation
2. Basic AI Chatbot
3. Agent and Tool System
4. Shopify Integration
5. Knowledge Base and RAG
6. Multi-Project Support
7. Dashboard and Management
8. Additional E-commerce Platforms (Scope doc) / Embeddable Widget (Plan doc) - **to be reconciled**
9. Advanced Features (Scope doc) / Additional Platforms and Commerce Actions (Plan doc) - **to be reconciled**
10. Production Readiness

## 10. Out of Scope for Initial MVP (unless explicitly approved)

Magento integration; BigCommerce integration; payment processing; autonomous refunds; autonomous order cancellation; autonomous order modifications; full checkout implementation; complex multi-agent architecture; voice chatbot; WhatsApp integration; advanced analytics; complex automation workflows; enterprise dedicated infrastructure; fine-tuning a custom AI model.

## 11. Reliability and AI Quality Requirements

- Avoid hallucinating product information.
- Avoid inventing policies or order details.
- Ask for clarification when a request is ambiguous.
- Handle API failures without making false claims.
- Use tools only when appropriate; validate tool arguments.
- Maintain project isolation.
- Handle conversation context correctly.
- Provide clear responses.
- Record important tool activity.
- Support testing against predefined scenarios.

## 12. Testing Strategy

- **Functional testing:** features work as expected.
- **Integration testing:** frontend, backend, database, AI and external platform APIs work together.
- **Project isolation testing:** one project cannot access another's documents, products, integrations, conversations, or credentials.
- **AI evaluation:** normal questions, typos, informal language, Hinglish, ambiguous requests, follow-ups, missing information, tool selection, incorrect or unavailable information, prompt injection attempts.
- **Security testing:** authorization, input validation, credential protection, project access, tool execution boundaries.

## 13. Development Approach

Incremental. For every feature: define the requirement; understand the design; implement a small part; review the code; test it; fix errors; document it; commit the working version; move on.

AI-assisted tools such as Claude help implement features, explain code, find issues and create tests. The implementation is not generated all at once. Claude works on clearly defined tasks and follows the approved architecture and scope.

## 14. Final Goal

A reusable, multi-tenant AI commerce assistant platform. A business creates a project, connects its store, uploads its knowledge, configures its chatbot, and installs the widget on its website. The central AI agent understands customer questions, retrieves relevant knowledge, accesses store information through authorized tools, and gives accurate help. The platform supports multiple businesses and e-commerce technologies while keeping their data, settings, users, integrations and conversations strictly separate, and remains modular, secure, maintainable and expandable.
