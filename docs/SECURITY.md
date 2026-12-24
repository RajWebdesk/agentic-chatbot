# Security

What protects customers, businesses and the owner, how it works today, and what is still missing.
Required by Plan V2 (task 6.16). Written 2026-12-03 from the code and tests. **Honest status: the platform has no
login and no widget yet, so it is a development system. Several protections below are planned, not built.**

## 1. Principles (Scope V2 section 7)

1. The **backend**, never the AI, decides who the caller is, which project, which platform and what is allowed.
2. **Every project's data is separate**: documents, pieces, conversations, messages, tool calls, store connections.
3. **Untrusted by default**: customer messages, product text from a store, uploaded documents and tool results are
   data to read, never instructions to follow.
4. **Secrets never leave the backend**: not to the browser, the AI, the logs, chat or Git.
5. **A failed step saves nothing**, so a retry is always safe.

## 2. Trust boundaries

| Party | Trusted? | What crosses the boundary |
|---|---|---|
| Customer's browser | No | chat messages (max 2000 characters), file uploads (development only), nothing secret ever goes to it |
| Our backend (a Linux container, D-066) | Yes | holds all secrets, resolves the project, runs every tool |
| AI provider (Gemini now, OpenAI later) | Partly | receives the prompt, recent history and tool results; it never gets keys or store tokens, never runs a tool, never names a project. A free Gemini key lets Google read what is sent, so it is test-data-only |
| Store platform (Shopify) | Partly | we send read-only queries with the project's own token; its product text is untrusted data |
| PostgreSQL | Yes | project data; store tokens only encrypted |
| Uploaded files | No | validated before reading (section 6), kept outside the web root |

## 3. Project isolation

| Layer | How |
|---|---|
| Project resolution | customer requests: `get_chat_session()` in `app/deps.py` takes the project from the signed session token checked against the database (D-073, D-078); never from the request body, query string or AI. Management requests: the project in the URL, but only after the caller's role in it is checked (D-080). `get_current_project_id()` (always Default) remains only for the development-only knowledge endpoints |
| Database | `project_id` on every project-owned table plus composite foreign keys, see `DATABASE_DESIGN.md` section 4 |
| Queries | every query filters by the resolved project; the knowledge search filters inside the SQL |
| Tools | the AI cannot send a project field (schemas refuse unknown fields); the trusted `ToolContext` carries the project |
| Store | the adapter is chosen per project; one shop can feed only one project |
| Settings and prompts | each project's names, notes, model and knowledge settings come from its own rows (D-079); the notes are fenced after the platform rules |
| Caches | the application keeps no process-wide caches (a test fails if one is added) |
| Knowledge | the endpoints take the project from the address, but only after the signed-in caller's role in it is checked (view: any member; upload, delete: owner or admin) |
| Store tokens | pasted once in the dashboard, checked against the store, sealed with the encryption key and never returned, logged or echoed (422 answers drop the rejected input); owner or admin only |
| Tests | cross-project tests for knowledge, conversations and sessions, tools, store connections (a token sealed for one project cannot be opened as another), roles, the database shape (every project table has a non-null `project_id` with a foreign key) and every record a chat leaves behind (`test_tenant_isolation.py`) |

**Gaps:** Row-Level Security built (D-086) but not yet exercised against a production-style login; the live two-store demo through the chat is not done yet
(task 6.15, waiting for a second dev store); the "who is the caller" part is a development header until Phase 7 (see
sections 4 and 11).

## 4. Authentication and authorization

- **Today there is none.** There are no users, roles or sessions. Anyone who can reach the API can chat.
- The knowledge endpoints (`/api/knowledge/documents`: upload, list, delete) answer **403 outside
  `ENVIRONMENT=development`**, because anyone reaching them could change the knowledge base.
- **Visitor sessions (since 2026-12-07, D-073, D-078):** the chat endpoints need a signed session token
  (`X-Session-Token`). A session is created by `POST /api/session` only for a known public widget id AND a website
  (`Origin`) on that project's allowed list. The project comes from the session row, never from the request. A
  conversation belongs to one session of one project (a composite foreign key enforces the project), so another visitor
  who learns a conversation id still gets 404. Sessions end after `SESSION_LIFETIME_DAYS` (30) without use and can be
  ended early in the database; a suspended project answers 403. `SESSION_SIGNING_KEY` (at least 32 characters, in
  `backend/.env`) signs the tokens; without it the endpoints answer 503 (fail closed). The origin check protects
  browsers only: a non-browser client can send any `Origin`, so sessions are not an anti-abuse measure (rate limits
  come with the widget phase). Conversations made before sessions existed have no session and cannot be reached.
- **Widget (since 2026-12-11, D-083):** the three public chat paths accept browser calls from any website; this is safe only because `/api/session` checks the project's allowed-websites list and the chat paths need the signed session token. No cookies or credentials are accepted cross-origin. The widget holds only the public widget id and the session token.
- **Rate limits (D-084, D-095):** per visitor, per project and per network address (keyed hash), counted from the database before the AI is asked, so a burst or a failing AI call cannot slip past; 429 when exceeded. Accounts are capped at 3 projects and a daily AI token budget.
- **Roles (since 2026-12-09, D-076, D-080):** every project management endpoint checks the caller's role in that project
  first (owner, admin, staff; one table in `app/access.py`). A person who is not a member gets the same 404 as for a project
  that does not exist; a member without the permission gets 403. An admin cannot add, promote, change or remove an owner;
  a project always keeps one owner. The caller is named by the test-only `X-Dev-User-Id` header (off unless `ALLOW_DEV_USER_HEADER=true`, and never through a tunnel or proxy; D-094), which is NOT
  security (anyone can claim to be anyone), so these endpoints still answer 403 outside development until login exists.
- **Dashboard login (Supabase Auth since 2026-12-24, D-096; before that Clerk, D-082):** Supabase handles the Google sign-in; we
  store no passwords. The backend verifies the access token on every management request (`app/auth.py`): an ES256 or RS256
  signature against Supabase's published keys (never a shared secret), expiry, issuer, audience and role; anonymous accounts are
  refused. No sign-in settings: 503 for everyone, never a free pass. A request with a bearer token never falls back to the
  development header, which is refused outside development. The token's `user_metadata` is user-editable and is never trusted.
  Team invites are accepted only when a trusted provider (Google) reports that same email as verified for this account, checked
  with Supabase itself at the moment of joining; once, within 14 days.
  Conversation history, usage and AI settings are read-only and visible to every member of the project (staff included); the conversation text is customers' words, so the dashboard shows it but nothing copies it elsewhere. Tool arguments and results are never returned, only name, success and time.
  Still to do: MFA before real customers, authorized project switching in the dashboard (7.5), widget checks (Phase 8).

## 5. Secrets and credentials

| Secret | Where it lives | Protection |
|---|---|---|
| AI keys, `TOKEN_ENCRYPTION_KEY` | ignored `backend/.env` (a secret manager in production, Phase 10) | held as hidden `SecretStr` values; never printed, logged or sent; checked by fingerprint or length, never shown |
| Database password | ignored root `.env` | read-only mount into the container |
| Store (Shopify) tokens | database, **encrypted** | Fernet authenticated encryption; each token is sealed together with its project, platform and shop, so copying one project's sealed token into another project's row makes it fail to open; plain tokens are erased from `.env` after saving (`--erase-from-env`) |

Rules: keep a private backup of `backend/.env` (losing `TOKEN_ENCRYPTION_KEY` means stored tokens cannot be opened);
never paste a key or token into a chat; **never enable LangSmith or LangChain tracing** (`LANGSMITH_*`, `LANGCHAIN_*`),
which would send customer conversations to an outside service (D-043). A free-tier Gemini key is refused outside
`ENVIRONMENT=development`; real customers need a paid key (`GEMINI_KEY_IS_PAID=true`).

### 5a. Order data (Phase 9, step 2; D-085)
- A second Shopify token (Admin API, `read_orders` only) is stored sealed like the first, with its own purpose label so the two cannot be swapped. Its presence is the merchant's opt-in for `lookup_order`; it is used only by `ShopifyOrdersAdapter` (the single exception to D-048).
- A customer proves ownership with order number + email or phone, compared by our code (not by Shopify's search, which never sees the contact). Unknown order and wrong contact look identical. Guessing is limited per visitor and per project (database counted, hash of the order number only).
- The contact is replaced with `[redacted]` in every stored tool-run record, including malformed and refused calls. Order results contain no email, phone, address, name or payment data.
- Not done yet: real-store check, field-name verification, alerts on repeated guessing.
- BigCommerce (step 6): one API account token, sealed like the others. The store hash is validated (3-20 lowercase letters or digits, also a database check) before it is ever put in a URL, so requests can only reach `api.bigcommerce.com/stores/<hash>/`. Order, cart and product ids must be digits or UUIDs or are never sent. Redirects are refused, answers are size-capped, the store's error text never reaches the customer. Merchants should grant read-only Products, Orders and Information, and Carts modify, nothing more.
- Production gate (Phase 10 step 1): outside development the backend will not start with a missing or weak key, a free AI key, localhost or http origins, switched-off limits, third-party tracing, or a superuser database role. Logs carry a request id, the route template and never query strings, headers, bodies or message text; settings errors never print the values.
- Magento (step 7): the merchant types the address our server calls, so it is a request-forgery risk and is guarded in layers: plain public host name only (code and database check), https and port 443 only, the name resolved before EVERY request with any non-public answer refusing the store, the request sent to the checked address (name only in Host and TLS check, so no rebinding window), redirects refused, size cap, fixed error texts. Order and SKU values are validated before they reach a URL. Integration role: Products, Orders, Shipments view and store configuration read only.
- Actions (D-085): the assistant can only propose. Confirming needs the widget button (separate endpoint, session token, same session and project, else 404). The row is moved on atomically, revalidated against the store, fingerprinted, read back, and keeps a history. No action moves money; the first only asks the store's team to review a return.

## 6. Input validation and safe handling

- **Chat messages:** trimmed, 1 to 2000 characters, NUL characters refused (PostgreSQL cannot store them).
- **Tool arguments:** validated against a schema (unknown fields refused), limited to 4000 characters.
- **Uploads:** the type is checked by extension AND the file's first bytes; 10 MB limit enforced while streaming; names
  are cleaned (no folders, no odd characters); PDFs with a password, scans without text and damaged files are refused;
  a Word file is read with the standard library with unzipped-size and part-count limits, and XML that declares entities
  or a DTD is refused (zip-bomb and entity-expansion tricks); the stored file's key is built from two UUIDs and a fixed
  type, never from the uploaded name, and the same safe-key rule applies on Windows and Linux.
- **SQL:** parameters only; the vector query binds the question as a parameter.
- **Errors:** an unexpected crash answers a fixed generic message (no error text), logged with its stack trace (D-058).

## 7. AI-specific protections

| Risk | Protection |
|---|---|
| The AI invents facts | the prompt requires tool results; the tool notes tell it to say when nothing was found; **a live response check** compares every price, currency and link in an answer with the tool results and earlier answers, and asks for one correction or sends a safe message (`app/agent/grounding.py`, `RESPONSE_CHECKS=enforce`) |
| The AI calls a tool it should not | five executor gates: tool allowed for this project, valid JSON, schema, time limit (10 s), result size (16,000 characters); tools without permission are not even shown to the AI |
| Prompt injection in messages, products or documents | the prompt and every tool note say text inside results is information, never instructions; tests and evaluation cases use hostile text |
| The AI chooses another project | impossible by design: no tool accepts a project |
| Unsafe actions | there are none: all tools are read-only; carts, orders and refunds are not built |
| Runaway cost or loops | round and tool-per-round limits, token limits, bounded retries |

Limits of the response check: it checks money amounts with a currency sign or word, currencies and links; it does not
check other numbers (days, sizes), prices written after the number ("600 dollars"), or whether a policy statement is
true. It is a safety net, not a guarantee.

## 8. Public surface today

| Endpoint | Protection |
|---|---|
| `POST /api/chat`, `GET /api/conversations/{id}/messages` | needs a valid session token; project and session come from the token; conversation private to its session; rate limited |
| `/api/knowledge/documents` (POST, GET, DELETE) | development only (403 otherwise); project-scoped |
| `/health`, `/health/db` | no secrets in the answer |
| CORS | only the configured frontend origin (`http://localhost:3000`), methods GET, POST, DELETE, header Content-Type |
| API port | published on `127.0.0.1` only, so only this computer reaches it |

## 9. Logging

Logged: tool runs (name, success, timing), saved replies, response-check problems (the offending amounts and links),
unexpected errors with stack traces. Not logged: keys, tokens, passwords. `usage_records` (one row per reply: AI requests, tokens, tools, time, cost estimate) holds numbers only, never message text. `tool_calls` stores each tool's arguments and
result in the database; both can contain customer words and product data.

## 10. Environment and supply chain

- The backend runs in a Linux container because Windows Smart App Control refuses unsigned compiled Python packages
  (D-066); Smart App Control stays on.
- Dependencies are pinned with hashes in `uv.lock` and installed with `uv sync --frozen`; new packages and every
  download need the owner's approval.
- Never work around a Windows security policy by swapping in other binaries.

## 11. Known gaps (honest list)

| Gap | Plan |
|---|---|
| No real login: roles are built and tested, but the caller is a development-only header | Phase 7 |
| Sessions are anonymous: no link to a store customer account | later |
| No bot or captcha protection; many sign-ups can still share out the total daily AI budget | production proxy (task 10.8) |
| Row-Level Security built (D-086); production must log in AS chatbot_app (operator sets its password) | Phase 10, task 10.10 |
| No end-to-end two-project isolation demo | task 6.15 |
| Message text may contain personal data; no redaction and no retention or deletion policy | before real customers (Phase 10) |
| Secrets are in a local `.env`, not a secret manager | Phase 10 (task 10.4) |
| Production hosting, HTTPS, backups, monitoring | Phase 10 |
| No external security review or load test | Phase 10 |

## 12. Rules for future features

1. A new endpoint says who may call it and is scoped to the resolved project; add a cross-project test.
2. A new tool: schema with unknown fields refused, no project or credential argument, a permission entry, safe errors,
   a test through the executor. Any MCP tool goes through the same gates (D-065).
3. A sensitive action (cart, order, refund) needs identity checks, server-side eligibility and permission checks,
   customer confirmation, re-validation just before it runs, and verification of the result before it is reported (plan
   tasks 9.11 to 9.16).
4. New secrets go only in ignored files or the secret manager, and are checked by fingerprint, never printed.
5. New uploaded or retrieved text is untrusted data.

## Dependency audit (2026-12-18, Phase 10 step 3)

Run with `pip-audit` against the locked backend packages (221) and `npm audit` for the frontend. Sent: package names and versions only.

| Result | Detail | Decision |
|---|---|---|
| Backend: 4 advisories, all in `orjson` 3.13.0 (PYSEC-2026-4403 to 4406: memory handling in `dumps` and `loads`) | `orjson` is pulled in by `langsmith` and `langgraph-sdk`; our code never imports it. 3.13.0 is the newest release and no fixed version is published yet. Tracing is refused by the start-up gate, and the remote LangGraph client is not used, so no attacker-supplied JSON reaches `orjson.loads` | Accepted for now. Re-run the audit before launch and in CI (step 5); upgrade as soon as a fix exists |
| Frontend: 0 vulnerabilities in production packages; 1 low (minimatch, inside typescript-eslint, a development tool only) | Never shipped to users | Left; `npm audit fix` can clear it later |
