# Phase 9 design: more platforms, order and cart tools, and safe actions

Status: **Agreed 2026-12-11: the owner accepted all seven recommendations in section 9 (D-085). Nothing is built yet.** Builds on Phase 3 (tools and the
executor), Phase 4 (the Shopify adapter), Phase 6 (project isolation) and Phase 8 (the public widget and its limits). Plan
tasks 9.1 to 9.16.

Platform facts below are what I believe about Shopify, BigCommerce and Magento from general knowledge. **Each one marked
"verify" must be confirmed against the platform's current documentation, and against a real store, before it is relied on.**

## 1. Goal

The assistant can do more than read the catalogue: it can tell a customer where their order is, show and change their cart,
check whether an order can be returned, and hand the customer to a human. It must never do something the customer did not ask
for, to an order that is not theirs, or report something that did not happen. Two more platforms (BigCommerce, Magento) work
through the same tools.

This is the first phase where the assistant touches a customer's personal data and the first where a mistake costs money or trust.
That is why it is built in the order of section 8: the safety machinery before the first action, not after.

## 2. What stays true (carried over, not re-decided)

- The backend decides who the caller is and which project it is (D-073). No tool accepts a project, an order id or a customer
  identity from the AI as a fact; they are arguments to be CHECKED (rules 1 to 3 of `SECURITY.md` section 12).
- Every tool goes through the executor's five gates (schema, permission, time, size, safe errors; D-065).
- Product text, order notes and everything returned by a store are untrusted data, never instructions.
- A failed step saves nothing, so a retry is safe (principle 5).
- Out of scope in `PROJECT_SCOPE.md` section 10 for the initial MVP: payment processing, full checkout, and autonomous refunds,
  cancellations or order changes. This note keeps those out (see section 6 and question 4).

## 3. The common adapter interface (tasks 9.1, 9.4)

Today `CommerceAdapter` (in `app/commerce/adapter.py`) has three operations and a `capabilities` set. The `Capability` names for
the new work already exist (`ORDER_LOOKUP`, `SHIPMENT_TRACKING`, `CART_READ`, `CART_WRITE`, `RETURN_ELIGIBILITY`) and no adapter declares them.

Design:

- **One small protocol per group**, not one giant one: `OrderAdapter` (look up an order, its shipments), `CartAdapter` (read a
  cart, add, change and remove lines). An adapter implements only the groups its platform supports and declares the matching
  capabilities. A tool calls `require_capability(...)` first, so an unsupported platform answers "this store cannot do that",
  never an error and never a guess (existing rule, Scope V2 5.9).
- **Normalized models** next to `Product` in `app/commerce/models.py`:
  - `Order`: public order number, status, payment status, fulfilment status, placed date, lines (title, variant, quantity), shipments.
  - `Shipment`: carrier, tracking number, tracking link, status, estimated delivery when the platform gives one.
  - `Cart`: id, lines, subtotal and currency, a link to the platform's own checkout page.
  - **Deliberately absent:** full address, phone, email, card or payment details. The tool cannot return what the model does not hold.
- **Capability table** in this note and in `ARCHITECTURE.md` per platform (task 9.4), kept honest by a contract test: one test
  suite that every adapter, including the mock store, must pass, and that asserts unsupported operations raise `UnsupportedCapabilityError`.

| Capability | Shopify | BigCommerce | Magento | Notes |
|---|---|---|---|---|
| Product search, details, stock | built | to build | to build | Phase 4 |
| Order lookup | Admin API, `read_orders` scope (verify) | Orders API (verify) | REST orders (verify) | needs a different credential than today's read-only Storefront token on Shopify |
| Shipment tracking | fulfilments on the order (verify) | shipments endpoint (verify) | shipments (verify) | |
| Cart read and write | Storefront API cart (verify) | Carts API (verify) | guest carts REST (verify) | each returns a checkout link |
| Return eligibility | no direct API: computed from order data and the store's policy | same | same | see section 5 |

## 4. Who is the customer? (task 9.11)

The widget is anonymous (D-073): a visitor session knows no name. Order data is personal, so the assistant must not hand it to
whoever asks. Three ways to prove "this is the owner of this order", from weakest to strongest:

1. **Order number plus the email or phone on the order (recommended to start).** What every support desk asks. The BACKEND compares
   the two against the store; the AI never sees which part failed. Any mismatch, unknown order or wrong store answers the same:
   "I could not find an order with those details". Guards: only a few attempts per session and per project per hour (extends
   `app/limits.py`, D-084), a short cool-down after failures, and a limit on how many different orders one session may try.
   Weakness: anyone who knows both order number and email (a forwarded confirmation) passes.
2. **The merchant's own logged-in customer.** The merchant's website signs a short-lived statement "this visitor is customer X"
   with a per-project secret and passes it to the widget; the backend verifies it. Strongest and gives cart ownership too, but
   the merchant must add code on their server. A later option, not the start.
3. **Shopify customer login inside the chat (Customer Account API).** Heavy, platform-specific, poor fit for BigCommerce and
   Magento. Not recommended.

Once verified, the session remembers "verified for order X" in the database (new, section 7) for a short time and only for
that order. Verification is per order, not per session, and is never taken from the AI's words.

## 5. The new tools

All new tools are read-only unless marked. Names are proposals.

| Tool | Does | Needs verified customer? | Risk |
|---|---|---|---|
| `lookup_order` (9.6) | status, items, shipment summary for ONE verified order | yes (section 4) | personal data |
| `track_shipment` (9.7) | carrier, tracking number and link, last status | yes | personal data |
| `get_cart` (9.8) | the visitor's current cart | cart belongs to this session | low |
| `change_cart` (9.8) | add, change quantity, remove a line | cart belongs to this session | low: reversible, no money moves |
| `check_return_eligibility` (9.9) | whether the order is inside the store's return window and what the policy says | yes | read-only, but the answer must come from order dates plus the policy text, never invented |
| `request_human_help` (9.10) | creates a support request with the conversation, shown in the dashboard | no | writes our own data only |

Cart design: the cart id is kept per visitor session (a new column or table, section 7), never trusted from the AI. **The assistant
never takes payment and never completes checkout:** it prepares a cart and gives the platform's own checkout link, so the
customer pays on the store's own page (matches the scope boundary). After every cart change the tool re-reads the cart and reports
what the STORE now holds, not what it asked for (task 9.16). Price and stock are re-checked at change time (task 9.14).

Returns: only ELIGIBILITY is built (read-only). Starting a return, cancelling an order or refunding are the real sensitive
actions and are question 4.

## 6. The sensitive-action framework (tasks 9.11 to 9.16)

Built once, before any action that changes an order or money, so the first such action cannot skip a step. The six steps map to the plan:

1. **Identify** (9.11): the verified customer and order from section 4.
2. **Authorize and check eligibility, server-side** (9.12): the backend, from the store's data, decides if the action is allowed (order status, return window, already shipped). The AI's opinion counts for nothing.
3. **Propose** (9.13): the tool does NOT act. It stores a **pending action** (what, on which order, exact parameters, a hash of them, session, conversation, expiry about 10 minutes) and the assistant explains it in plain words from the stored record.
4. **Confirm** (9.13): the customer presses a **Confirm button in the widget**, which calls a separate backend endpoint with the pending action's id. **Typing "yes" to the AI is not a confirmation**, because the model can be talked into anything; only the button (a real browser event, over the session token) counts. Cancelling or expiry ends it.
5. **Revalidate, then execute** (9.14, 9.15): on confirm, the backend re-reads the order, re-runs the eligibility check, and compares the parameters with the stored hash. Anything changed: stop and tell the customer. It then executes with an **idempotency key** (the pending action's id), so a double click or a retry never acts twice; where the platform offers no idempotency, the action is marked "in progress" first and a retry reads the outcome instead of repeating it.
6. **Verify and report** (9.16): after executing, the backend reads the result back from the store. The customer is told what the STORE shows. A failure or an unclear outcome is reported as "I could not confirm this; support has been asked to check" and creates a support request. The assistant never says "done" without a verified result.

Every pending action keeps its full history (proposed, confirmed, executed, verified or failed, with times) as the audit trail. The assistant's tool for proposing is the only one it has; it has no tool to confirm.

Scope guard: until the owner says otherwise (question 4), the framework ships exercised only by actions that create a
REQUEST for a human (for example "request a return") and by tests with a throwaway action; nothing moves money.

## 7. Data and migrations (to be shown before applying, as always)

- `store_connections`: widen the platform check to `('shopify','bigcommerce','magento')`; add what each platform needs (BigCommerce store hash; Magento base URL). **Magento's base URL is an address we would call from our server: it must be https only, resolved, and refused if it points at a private or internal address (server-side request forgery).** Shopify avoids this today because its domain pattern is fixed.
- `visitor_sessions` (or a child table): the cart id, the orders verified in this session (with a time), and failed-verification counts.
- `pending_actions`: project, session, conversation, kind, order reference, parameters, hash, status and history, expires, result.
- `support_requests`: project, conversation, reason, status, created, handled by.
- All carry `project_id` with the same composite foreign keys and isolation tests as every other table (`DATABASE_DESIGN.md` section 4).

## 8. Privacy and security points specific to this phase

- **`tool_calls` stores each tool's arguments and result** (`SECURITY.md` section 9). For order tools those hold an email or phone. They must be **redacted before they are stored** (keep only whether verification passed), and conversation messages containing them are a retention question for Phase 10.
- The result of an order tool is trimmed to the normalized fields above, and the response check (`app/agent/grounding.py`) is extended to cover order numbers, tracking numbers and dates so the assistant cannot invent them.
- Order and tracking lookups are a data-enumeration target: per-session and per-project limits, identical "not found" answers, no hint about which part was wrong.
- A store credential that can read orders is more powerful than today's read-only Storefront token. It is sealed like the current token (`app/security/crypto.py`), shown nowhere, owner or admin only to connect, and it needs the least scope the platform allows.
- Order and shipment text from a store (notes, carrier messages) is untrusted: shown as data, never followed.
- Dashboard (Phase 7) gets: pending and past actions per project, support requests, and a switch per project to turn order and cart tools on (default off), so a merchant opts in.

## 9. Questions for the owner (all answered "agree" on 2026-12-11; the recommendation of each is what was chosen)

1. **Platform order.** Recommended: finish Shopify orders, carts and the safety framework FIRST (Shopify is connected and working), then BigCommerce (free sandbox stores), then Magento last (it needs a self-hosted test instance, the heaviest to run). Alternative: BigCommerce before the framework. Do you agree with the order?
2. **How a customer proves an order is theirs** (section 4). Recommended: order number plus email or phone now; the merchant-signed logged-in customer later. Agree?
3. **Carts.** Recommended: the assistant builds and edits the cart and gives the store's own checkout link; it never takes payment. Agree?
4. **Which sensitive action comes first, if any.** Recommended: none that moves money. Build the framework, and let the first real action only CREATE A REQUEST for a human (return request, cancellation request) that a staff member approves in the dashboard. Autonomous cancellations and refunds stay out until you decide otherwise. Agree?
5. **Support escalation delivery** (task 9.10). Recommended: requests appear in the dashboard now; email alerts later when a mail provider is chosen (the same open question as invite emails). Agree?
6. **Shopify credential for orders.** Reading orders needs a different Shopify access than today's read-only storefront token (an Admin API token with an orders scope, and possibly extra approval for customer data; verify). This one is yours to do on the dev store when we reach step 2, as the Clerk keys were. OK to proceed that way?
7. **Test stores.** A BigCommerce trial or sandbox store, and later a Magento test instance (we can run one in Docker). Are you happy to create the BigCommerce one when we reach it?

## 10. Build order (each step shown to you before it starts; migrations and downloads need your approval)

1. **Interface and contract tests** (9.1, 9.4): the order and cart protocols, normalized models, the capability table, and one shared test suite run against the mock store. No migration, no store changes.
2. **Order and shipment lookup on Shopify with customer verification** (9.6, 9.7, 9.11 part): needs the order credential (question 6), the verification flow, redaction of stored arguments, limits, grounding extension, a migration for verification state. Read-only.
3. **Cart tools on Shopify** (9.8): cart per session (migration), reads and changes with re-read and re-check, checkout link, widget display.
4. **The sensitive-action framework and return eligibility** (9.9, 9.12 to 9.16): `pending_actions`, the confirm endpoint and widget button, revalidation, idempotency, outcome check, audit trail, and a first harmless action; adversarial tests (talk the model into confirming, replay, expired, another session's action, changed order).
5. **Support escalation and dashboard views** (9.10): `support_requests`, dashboard lists, the per-project opt-in switch.
6. **BigCommerce adapter** (9.3, 9.5): connection and credentials, search and details first, then orders and carts as the platform allows, passing the shared contract suite.
7. **Magento adapter** (9.2, 9.5): after the SSRF-safe connection rules, with a Docker test instance.
8. **Cross-platform and safety tests** (9.5): the same questions across platforms, capability differences answered honestly, and the sensitive-action checks run against every adapter.

## 11. How we will know it works

- Unsupported capability on any platform: a plain answer, not an error and not a guess; the contract suite proves it.
- A wrong order number, wrong email, another project's order and another session's order all get the same "not found" answer.
- The model cannot confirm an action: a test sends every phrasing of "yes, do it" and nothing executes without the button's endpoint call.
- A double confirm, a replay and an expired confirm execute zero or one time, never twice.
- Stored tool records contain no email, phone or address.
- The cart the customer sees is the cart the store holds.
- Two projects on two platforms answer only from their own stores (the isolation suite extended).

## 12. Risks

| Risk | Mitigation |
|---|---|
| A stranger gets someone's order details | verification (section 4), identical refusals, limits, trimmed data, redacted storage |
| The model acts without the customer meaning it | confirmation only through the widget button; the model has no confirm tool |
| An action runs twice or half-runs | idempotency key, "in progress" marker, outcome read-back |
| The assistant claims a result that did not happen | report only what the store read-back shows; grounding extended |
| A platform differs from what we assumed | capability table, verify marks above, contract suite, real-store checks |
| Magento's address field is abused to make our server call internal systems | https only, resolve and refuse private addresses, no redirects |
| Scope creep into payments and refunds | out of scope until the owner decides (question 4) |
| Personal data lingers in logs and history | redaction now, retention policy in Phase 10 |
