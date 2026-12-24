# Database Design

How the data is organised, how projects (businesses) are kept apart, and what is still missing.
Required by Plan V2 (task 6.16). Facts here were generated from the real models and migrations on
2026-12-03; if a table changes, update this file in the same change.

## 1. Overview

- **PostgreSQL 16 with the pgvector extension**, running in Docker (`docker-compose.yml`). Tables are changed only
  through **Alembic migrations** (`backend/migrations/versions`), never by hand.
- **Project isolation rule (D-011):** every project-owned table has a `project_id` column, and every query that
  reads or writes project data filters by the project the backend resolved. The AI never names a project.
- Identifiers: project-owned rows use random UUIDs (cannot be guessed or counted); high-volume child rows
  (`messages`, `tool_calls`, `knowledge_chunks`) use increasing numbers.
- Times are stored with a time zone (`timestamptz`) and default to the database clock.

## 2. Tables

| Table | Holds | Owned by a project? |
|---|---|---|
| `projects` | One row per business (`id`, `name`, `created_at`). Today only the built-in Default project exists | is the project |
| `conversations` | A chat: `project_id`, `status` (`open` or `closed`), `created_at`, `updated_at` | yes |
| `messages` | Every customer and assistant message: `conversation_id`, `project_id`, `role` (`user` or `assistant`), `content` | yes |
| `tool_calls` | The audit trail of every tool the AI asked for: tool name, arguments, `ok`, `error_code`, the full result the AI received, `duration_ms`, its reply (`message_id`) and position (`sequence`) | yes |
| `support_requests` | A customer asked for a human: `session_id`, `conversation_id`, `reason`, `status` (open, handled), `handled_at`, `handled_by`; composite foreign keys to the session and conversation of the same project | yes |
| `verified_orders` | Which orders a visitor session has proved it owns: `session_id`, `order_number`, `project_id`, `verified_at` (no contact data); composite foreign key to the session of the same project | yes |
| `pending_actions` | A proposed sensitive action: `kind`, `order_number`, `parameters`, `params_hash`, `status` (pending, executing, executed, failed, refused, cancelled, expired), `history` (audit trail), `result`, `expires_at`; composite foreign keys to the session and the conversation of the same project | yes |
| `visitor_carts` | Which store cart belongs to which visitor session: `session_id` (primary key), `project_id`, `cart_id` (the store's id, server-side only), timestamps; composite foreign key to the session of the same project | yes |
| `store_connections` | How a project reaches its store: `platform` (`shopify`, `bigcommerce` or `magento`), `shop_domain` (for BigCommerce, the store hash, checked as 3-20 lowercase letters or digits; for Magento, the public host name, checked as a plain host name), `token_kind`, **`encrypted_token`**, `key_version`, `status` (`active` or `disabled`); optional **`admin_encrypted_token`**, `admin_key_version`, `admin_updated_at` (the read_orders token, all three or none) | yes |
| `knowledge_documents` | Uploaded files: cleaned `filename`, `title`, `kind` (`txt`, `pdf`, `docx`), `size_bytes`, `content_sha256`, `status` (`processing`, `ready`, `failed`), `error_code`, `error_message`, `chunk_count`, `embedding_model`, `storage_key` | yes |
| `knowledge_chunks` | The searchable pieces of a document: `document_id`, `project_id`, `chunk_index`, `heading`, `content`, **`embedding vector(768)`**, `embedding_model` | yes |
| `usage_records` | What each assistant reply used (one row per reply, numbers only): `provider`, `model`, `model_calls`, `input_tokens`, `output_tokens`, `tool_calls`, `latency_ms`, `guard` (what the response check did), `estimated_cost_micros` (empty unless prices are configured) | yes |
| `chat_attempts` | One row per chat message let through to the AI: `session_id`, `project_id`, `created_at`, never text. The rate limits count these; the clean-up removes them after 2 days | yes |
| `connection_test` | A leftover table from Phase 1 that proves the database works | no |

Not stored on purpose: store tokens in plain text, API keys, passwords, uploaded file contents as database
columns (the original file lives in `backend/uploads/knowledge`, its key is in `storage_key`).

## 3. Relationships

```
projects 1 --- * conversations 1 --- * messages 1 --- * tool_calls
projects 1 --- * knowledge_documents 1 --- * knowledge_chunks
projects 1 --- 0..1 store_connections
messages (assistant) 1 --- 0..1 usage_records
```

## 4. How the database itself enforces isolation

Application code filters by project, but the database also refuses wrong combinations, so a coding mistake
cannot silently attach data to another project:

| Rule | Mechanism |
|---|---|
| A message always belongs to its conversation's project | composite foreign key `messages (conversation_id, project_id) -> conversations (id, project_id)`, delete cascades |
| A tool call always belongs to its message, conversation and project | composite foreign key `tool_calls (message_id, conversation_id, project_id) -> messages (id, conversation_id, project_id)`, delete cascades |
| A usage record always belongs to its reply's conversation and project, and a reply has at most one | composite foreign key `usage_records (message_id, conversation_id, project_id) -> messages (id, conversation_id, project_id)`, delete cascades, unique `message_id` |
| A knowledge chunk always belongs to its document's project | composite foreign key `knowledge_chunks (document_id, project_id) -> knowledge_documents (id, project_id)`, delete cascades |
| One store per project, and one project per shop | unique `store_connections (project_id)` and unique `(platform, shop_domain)`, so a shop can never feed two businesses |
| The same file cannot be uploaded twice into one project | unique `knowledge_documents (project_id, content_sha256)` (two projects may each upload it) |
| Only valid values | CHECK constraints on `status`, `kind`, `role`, `platform`, sizes, counts, and the Shopify domain pattern `^[a-z0-9][a-z0-9-]*\.myshopify\.com$` |

**Not in place yet:** PostgreSQL Row-Level Security (spiked 2026-12-09; adopted for Phase 10 by D-081, plan task 10.3). Today isolation rests on
the composite foreign keys, project filters in every query (including the knowledge search SQL) and tests.

## 5. Vector search (pgvector)

- `knowledge_chunks.embedding` is `vector(768)`; the model name is stored on every chunk so documents can be
  re-embedded after a model change (scores from different models are not comparable).
- Search is exact cosine distance **inside one project** (`WHERE project_id = ...`), with a similarity cut-off
  (default 0.60). There is no approximate (HNSW) index on purpose: with a project filter it can return too few rows,
  and exact search is fast at this size (D-057).

## 6. Migrations

| Revision | What it adds |
|---|---|
| 0001 | `connection_test` and the pgvector extension |
| 0002 | `projects` (with the built-in Default project), `conversations`, `messages` |
| 0003 | `tool_calls` |
| 0004 | `store_connections` |
| 0005 | `knowledge_documents` and `knowledge_chunks` |
| 0006 | `usage_records` (applied 2026-12-03 with the owner's approval) |
| 0007 | `projects` + `public_widget_id`, `status`, `updated_at`; new `project_settings`, `project_origins` (origin unique across all projects), `project_members` (applied 2026-12-07 with the owner's approval; design in `PHASE6_DESIGN.md`) |
| 0008 | new `visitor_sessions`; `conversations.session_id` (nullable) with composite foreign key (session_id, project_id) (applied 2026-12-07 with the owner's approval) |
| 0020 | new `chat_attempts`; a website address is unique per project (no longer across all); `projects.created_by` (filled with each project's first owner); functions `app_projects_created_by` and `app_account_ai_tokens` (applied 2026-12-24 with the owner's approval) |

Apply with `docker compose run --rm backend python -m alembic upgrade head`. A new migration is always shown to the
owner before it is applied (working agreement).

## 7. Known gaps and planned changes

| Gap | Planned |
|---|---|
| `projects` has only a name: no business details, platform type, settings, chatbot configuration or public widget id | Phase 6 (tasks 6.1, 6.3, 6.4) |
| No users, memberships or roles | Phase 6 and 7 |
| No customer or session identity on conversations: whoever holds a conversation id can read it within the project | Phase 6 (task 6.13, D-063) |
| No retention or deletion policy for conversations and messages | decide before real customers (Phase 10) |
| Message text may contain a customer's personal details; there is no redaction | decide before real customers (Phase 10) |
| No Row-Level Security | task 6.14 |

## 8. Checklist for a new table

1. Does it belong to a project? Then add `project_id` and an index starting with it.
2. If it hangs off another project-owned table, use a **composite foreign key** that includes `project_id`.
3. Add CHECK constraints for every fixed set of values and every number that must not be negative.
4. Store secrets only encrypted (see `SECURITY.md`); never log them.
5. Write an isolation test: project A cannot read, change or delete project B's rows.
6. Show the migration to the owner before applying it, and update this file.
