# Phase 10 design: production readiness and launch

Written 2026-12-18, before any Phase 10 code. Covers plan tasks 10.1 to 10.16. Nothing here is built yet. Every step below is
shown to the owner before it starts; migrations, downloads, paid services and anything that touches a real account need approval.

**What I know and do not know.** Section 2 is read from this repository. The hosting facts in section 5 (what each kind of
provider offers, prices, limits) are general knowledge and are NOT checked against any provider's current documentation; I will
check the chosen provider's own documents before building on it.

## 1. Goal

Move from "works on the owner's PC with fakes and a free AI key" to "a small number of real merchants can safely use it".
Completion criterion from the plan: critical functional, integration, security, tenant-isolation, recovery and AI evaluations
pass, and the system is ready for CONTROLLED onboarding (a few merchants, not open signup).

## 2. Where we start (facts from the code)

**Already production-shaped**
- Backend in Docker on Linux; migrations with Alembic; 1939 tests; settings only from environment variables; secrets never logged.
- Tenant isolation by composite foreign keys, per-project filters, role checks on every dashboard endpoint, a signed visitor
  session for the widget, public CORS limited to four path families, rate limits counted from the database (D-084).
- Store tokens encrypted (Fernet, key from the environment); Magento address guard (SSRF); sensitive actions need a button press.
- `/health` and `/health/db` exist. App logs go to the console as plain text.

**Not production-ready (each is a task below)**
1. The image is a development image: source mounted, `--reload`, runs as root, no production start command.
2. Database: one superuser-style role bypasses every row policy; no Row-Level Security yet (D-081); no backups.
3. The development login stand-in `X-Dev-User-Id` is gated by `ENVIRONMENT=development` (tested), but production has never been run.
4. Clerk is not set up, so the dashboard has never run against real sign-in.
5. The AI key is a FREE Gemini key: test data only (D-045). Real customers need a paid key and a data-handling decision.
6. Invented knowledge documents still exist for development (D-057 point 8: "removed before Phase 10").
7. Uploaded knowledge files live in `backend/uploads` on local disk behind `LocalFileStorage`; a deployed container's disk is not durable.
8. Logs are unstructured text; no error tracking; no metrics or alerts.
9. Rate limits see the proxy, not the visitor, once deployed; the backend stores no IP addresses (D-084).
10. No CI: tests run by hand. No frontend container or build pipeline; the widget file is served by the frontend.
11. Live checks of Shopify, BigCommerce and Magento orders and carts have never run (field names unverified).
12. No load test, no failure drills, no evaluation run against a paid model.

## 3. Principles for this phase

1. **Launch is controlled.** A merchant is added by the owner; there is no public signup flow. The first merchants are friendly
   and know it is new.
2. **Nothing real before the basics.** No real customer data, no paid key in use, until sections 4.1 to 4.4 are done and tested.
3. **Every environment difference is a setting, not a code path.** Production is development with different environment variables
   and the development-only conveniences switched off (and tests that prove they are off).
4. **Reversible first.** Backups and a rehearsed restore come before the first real row.
5. **Plain-language runbooks.** The owner is not a full-time operator: deployment, rollback, restore, rotating a key, onboarding a
   merchant and "something is wrong" are each a short written procedure.

## 4. What gets built (grouped; each group ends in tests or a rehearsal)

### 4.1 Hardening the application (tasks 10.9, 10.10, part of 10.7, 10.8)  -- mostly code, no vendor needed
- **Production start-up checks.** On start in any environment other than development the backend refuses to run if: the dev
  header is enabled, the token key or session key is missing or weak, CORS is `localhost`, Clerk issuer is missing, the database
  role is a superuser, or tracing to a third party is on. A test per check. (Today some are checked per feature; this is one gate.)
- **Production image.** Separate stage: source copied in, no `--reload`, non-root user, a real server command (uvicorn workers
  behind the platform's proxy), read-only root where possible, health check, no dev tools. Same `uv.lock`.
- **Structured logs.** JSON lines with a request id and project id (never tokens, contacts or message text), one line per
  request, errors with a stack. Request id returned in a header so a customer report can be matched.
- **Client address for limits.** Trust the proxy's forwarded address only from the configured proxy; add per-address limits next
  to the per-session ones (a bot that makes new sessions is the real abuse case). Stores a hash, not the address.
- **Auth and access review.** A written list of every endpoint with its permission, checked against the existing boundary matrix
  test; confirm there is no endpoint outside the matrix. Review Clerk claims handling once real keys exist.
- **Security pass.** Dependency audit (pinned versions against published advisories), a secrets scan of the repository history,
  headers (HSTS, content type options, frame options on the dashboard, a content security policy for it), upload re-check.

### 4.2 Row-Level Security (task 10.3, D-081)
Second database role without superuser rights for the application; a policy on every table that holds project data; the
project set per transaction with `set_config(..., true)`; the migration role stays separate. Tests run under the app role, and
a new test proves that a query WITHOUT the project set returns nothing. This is the riskiest code change of the phase, so it is
its own step with its own migration shown to you first.

### 4.3 Hosting, domain, secrets (tasks 10.1, 10.2, 10.4, 10.5) -- needs owner decisions (section 6)
Frontend, backend and database hosted; one domain with HTTPS; secrets in the host's secret store, not in files; separate
staging and production, each with its own database, keys, Clerk app and Shopify/BigCommerce/Magento test stores. A
deployment is one documented command or button; rollback is the previous image.

### 4.4 Data safety (tasks 10.3, 10.13)
- Managed PostgreSQL with pgvector, private network only, TLS, automatic daily backups plus point-in-time recovery if the
  provider offers it.
- A **restore rehearsal** into a scratch database, timed and written down, before launch (a backup never restored is a hope).
- Knowledge uploads moved to durable object storage behind the existing `LocalFileStorage` interface; keys unchanged.
- Retention: how long conversations, visitor sessions and tool-run records are kept, with a scheduled clean-up and a delete
  path for one merchant's data on request. (Needs your decision, question 7.)

### 4.5 Watching it (tasks 10.6, 10.7, 10.16)
- Uptime check on `/health` and `/health/db` from outside; alerts to the owner by email or phone.
- Error tracking (backend and frontend) with personal data scrubbed before it leaves.
- A small operations view: AI calls, latency, errors, tool failures, token cost per project (extends `usage_records`), and
  an alert when daily cost passes a ceiling you set.
- Daily limits on AI spend per project and in total, so a loop or an attack cannot produce a surprise bill.

### 4.6 Proving it (tasks 10.10, 10.11, 10.12, 10.14)
- **Isolation and security suite** re-run under the app role with RLS on, plus new hostile tests against the deployed staging
  site (cross-project ids, forged tokens, widget on a non-allowed site).
- **Failure drills**, each written down with the result: database down and back, AI provider down or slow, store API down,
  a bad deploy rolled back, a worker killed mid-request, a full disk, an expired key.
- **Load test** on staging with a realistic mix (chat turns with and without tools, widget session creation, dashboard reads),
  to find the limits of one small instance and what the AI provider's rate limits mean for concurrency.
- **AI quality and safety evaluation** (`backend/evals` exists): the existing harness run with the paid model against a larger
  set including injection attempts, order-privacy probes, wrong-language and refusal cases; thresholds agreed before running.

### 4.7 Documents (task 10.15)
Launch checklist, runbooks (deploy, rollback, restore, rotate a secret, add a merchant, merchant offboarding, incident), a
merchant-facing install and "what the assistant can and cannot do" page, a plain privacy notice draft for merchants to adapt
(not legal advice; I am not a lawyer and you should have one review it), support process, and retiring the invented
documents and development-only paths.

## 5. Hosting options (general knowledge, to be verified before use)

The backend is a normal stateless web container plus PostgreSQL with pgvector, so it fits any of: a container platform (the
"deploy this image" kind), a managed Kubernetes service, or one virtual machine running Docker. The frontend (Next.js 16) fits
a platform built for it or the same container route. Trade-off, in short:

| Option | Effort | Control | Typical monthly cost for a small launch | Main risk |
|---|---|---|---|---|
| A. Managed platforms (container host + managed database + frontend host) | lowest | medium | low tens of US dollars | provider limits and pricing change; check that the database supports pgvector |
| B. One virtual machine with Docker Compose | medium | highest | lowest | you own patching, backups and uptime |
| C. Big-cloud managed services | highest | high | higher | complexity beyond what a first launch needs |

Recommendation: **A**, with the database on a provider that offers pgvector, automatic backups and point-in-time recovery.
Exact vendors are your choice (question 1); I will not sign up to anything, enter payment details or create accounts for you.

## 6. Questions for the owner (each with my recommendation)

1. **Hosting (D-012).** Option A, B or C? Do you already have an account anywhere, or a country/region requirement for where
   customer data lives (India-based stores suggest an Indian or nearby region for speed and for data-location rules)?
2. **Domain.** Which domain and subdomains (for example `app.` for the dashboard, `api.` for the backend, and where the
   widget script is served)? Recommended: three subdomains of one domain you own, with the widget script from the frontend host.
3. **AI provider and key.** Move to a paid key before any real data. Stay on Gemini (paid) or add a second provider as a
   fallback? Recommended: Gemini paid first, with a monthly spend cap set in the provider's console; the second provider is a
   later option. Data-use terms of the chosen paid plan must be read by you (training on customer data, retention).
4. **Error tracking and monitoring vendor.** Recommended: one external uptime monitor plus one error tracker with a free or
   small paid tier; both configured to strip personal data. Never LangSmith tracing (standing rule).
5. **Secrets.** Use the hosting platform's own secret store (recommended) rather than a separate vault service for a first launch.
6. **Staging.** A full second environment (recommended; costs a little more) or deploy straight to production with feature
   switches? Recommended: staging, because failure drills and load tests must not run on real merchants' data.
7. **Retention and privacy.** How long to keep conversations and visitor sessions (recommended default: conversations 90
   days, visitor sessions 30 days, tool-run records 30 days, merchant-configurable later), and who answers a deletion request.
   Please have the privacy notice and merchant terms checked by a lawyer before the first merchant signs.
8. **Who is the first merchant, and how many?** Recommended: 1 to 3 known merchants, on a store you already have admin access
   to, so live checks of orders and carts (Shopify, then BigCommerce, then Magento) can happen with real catalogues and
   without risk to strangers.
9. **Support and incident contact.** One email and one phone number for alerts; who is on call (probably you); working hours
   promised to merchants (recommended: none promised in writing at launch beyond "best effort next business day").
10. **Pricing and cost cap.** Not a build task, but the AI spend cap in 4.5 needs a number: what monthly total are you
    willing to pay before the system stops answering and tells you?
11. **Code repository host (for CI).** Is the project in a hosted Git repository (and which), or only on your PC? CI, staging
    deploys and a safe copy of the code all need one. Recommended: a private hosted repository, with the Phase 7 to 10 work
    committed first (it is all uncommitted today, which is itself a risk: one disk failure loses it).

## 7. Build order (each step shown to you first; your approval needed for migrations, downloads, paid or account actions)

1. **Production start-up gate, production image, structured logs, request ids** (4.1 first half). Code only; no vendor. Tests.
2. **Row-Level Security** (4.2). Migration shown to you before applying. Tests under the app role.
3. **Client-address limits, security headers, dependency audit, access review document** (4.1 second half).
4. **Durable file storage interface, retention clean-up job, per-project and total AI spend ceilings** (4.4, 4.5 part). One
   migration likely (retention bookkeeping); shown first.
5. **CI**: tests, type checks, build and dependency audit on every change (needs your repository host; question below).
6. **Staging environment**: hosting, domain, HTTPS, secrets, database with backups (4.3, 4.4). Needs your accounts and
   decisions 1, 2, 5, 6. I give exact steps; you perform the account and payment parts.
7. **Monitoring, error tracking, alerts** (4.5), wired to staging first.
8. **Clerk and the dashboard live on staging**, then the live store checks (task 9.5) with the first merchant's or your own
   test stores.
9. **Failure drills, restore rehearsal, load test** (4.6) on staging; fix what they find.
10. **AI evaluation with the paid key on staging** (4.6); agree thresholds first.
11. **Documents and launch checklist** (4.7); production environment built from the same steps; first merchant onboarded.

Steps 1 to 5 need nothing from you except approvals. Steps 6 onward need your accounts and decisions.

## 8. What can go wrong (risks)

| Risk | Mitigation |
|---|---|
| RLS change breaks a query that worked | Own step, own migration, full suite under the app role, a test that a missing project returns nothing, rehearsed rollback |
| A provider's limits or pricing differ from what I believe | Check their own documents before building; keep adapters (storage, database) behind interfaces already in the code |
| AI cost runaway (loop, attack, big merchant) | Rate limits already exist; add spend ceilings and an alert (4.5) |
| Field names of store APIs are wrong in production | Live checks on real test stores before any merchant relies on orders or carts; tools are OFF by default per project |
| Lost data | Backups plus a timed restore rehearsal before launch |
| A secret leaks | Start-up gate refuses weak or missing keys; rotation runbook; key version column already exists for tokens |
| Free-tier AI key used with real data by mistake | Start-up gate in production requires the key type setting you confirm; documented rule |
| Owner is the only operator | Runbooks, alerts to phone, a small controlled number of merchants, no promises of round-the-clock support |
