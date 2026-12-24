# Deployment guide (Phase 10, step 6) — host-independent

Written before a hosting provider was chosen (owner question 1), so every step says WHAT must be true, not which button to press.
When the provider is chosen, add a short "On <provider>" section at the end. Staging and production use the same steps with different
values and different accounts, databases, keys and Supabase projects. Nothing from staging is ever reused in production.

**The free setup the owner chose (Neon, Supabase, Render, Netlify) has its own step-by-step guide: `GO_LIVE.md`.**

## 1. What runs where

| Part | What it is | Notes |
|---|---|---|
| Backend | the production image (`docker build --target production ./backend`) | starts with `python -m app.serve`; exits 1 and names the problem if settings are unsafe; listens on 8000; health check `/health` |
| Database | PostgreSQL 16 with the `vector` extension | private network only, TLS, automatic daily backups (point-in-time recovery if offered) |
| Frontend | Next.js 16 (dashboard, sign-in, `widget.js`) | any host that runs Next.js; set the variables in section 4 |
| Sign-in | a Supabase project per environment | the backend only verifies tokens |
| Domain | one domain, three names: `app.` (dashboard and `widget.js`), `api.` (backend), the apex for a public page | HTTPS on all; the host's proxy terminates TLS |

## 2. Database, first time (once per environment)

1. Create the database with the `vector` extension available (`CREATE EXTENSION vector;` as the owner, if the provider requires it).
2. Use the OWNER login (the one the provider gave you) ONLY for migrations and operator scripts. Run migrations from the production image:
   `alembic upgrade head` with `POSTGRES_USER`/`POSTGRES_PASSWORD` set to the owner.
3. Migration 0017 created the role `chatbot_app` with no login. Give it one, by hand, with a long random password (never in a file):
   `ALTER ROLE chatbot_app WITH LOGIN PASSWORD '<generated>';`  — on some managed databases the owner may not be allowed to grant
   `LOGIN`; if so, ask the provider's support or use their role-management screen. The role must stay NOSUPERUSER and NOBYPASSRLS.
4. Put that role and password in the BACKEND's settings (`POSTGRES_USER=chatbot_app`). The backend refuses to start as a superuser,
   as a role that bypasses row policies, or with `DATABASE_SET_ROLE` set (it checks this on start).
5. Check: start the backend; `/health/db` answers `ok`; the log has no "unsafe configuration" lines.

## 3. Secrets (the host's secret store; section 5 of the design: recommended)

Create each once per environment; never reuse across environments; never put one in chat, in this repository or in an image.

| Setting | How to create it |
|---|---|
| `TOKEN_ENCRYPTION_KEY` | `python -m scripts.make_encryption_key` (see its help). Losing it makes every saved store token unreadable: store it in the secret store AND keep one offline copy |
| `SESSION_SIGNING_KEY` | `python -m scripts.make_session_key`. Changing it ends every visitor session (harmless, they restart) |
| `POSTGRES_PASSWORD` | a long random password for `chatbot_app` |
| `GEMINI_API_KEY` | a key from a billing-enabled Google Cloud project, with a monthly budget alert set in Google's console |
| `SUPABASE_SECRET_KEY` | from that environment's own Supabase project (server only) |

Rotation: change the value in the secret store, redeploy. `TOKEN_ENCRYPTION_KEY` cannot be rotated without re-saving every store connection.

## 4. Settings

Backend: `backend/.env.production.example` lists every setting with its safe value (names only). Frontend:

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_API_URL` | the backend's https address |
| `NEXT_PUBLIC_SUPABASE_URL` / `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | that environment's Supabase project (public values) |

`TRUSTED_PROXY_HOPS` must be the number of proxies in front of the backend (1 on most platforms); the backend refuses to start
with 0, because every visitor would then share one address limit.

### Changing to a paid GPT model

1. Set `AI_PROVIDER=openai`, `OPENAI_API_KEY` and `OPENAI_MODEL`, and the two `AI_*_PRICE_PER_MILLION_TOKENS` settings so that
   `LIMIT_AI_COST_MICROS_TOTAL_DAY` can cap spending in money.
2. Upload every knowledge document again: pieces made with the Gemini embedding model are no longer searched.
3. Measure `KNOWLEDGE_MIN_SIMILARITY` again on real questions. 0.60 was measured with Gemini and scores are not comparable
   between models; keeping it may hide every document.
4. Run the evaluation (`backend/evals/run_eval.py`) before customers see it.

Sign-in (Supabase): switch on the Google provider, set the Site URL and the `/auth/callback` redirect URL to the dashboard's
address, and use an asymmetric signing key (ES256 or RS256). Steps in `GO_LIVE.md`.

## 5. Deploy, check, roll back

1. On your machine: `python scripts/check_all.py` must pass.
2. Build the production image and give it a version tag (the date and a counter is enough). Keep the previous image.
3. Run migrations with the owner login (a one-off job from the same image: `alembic upgrade head`). Migrations here are additive;
   take a backup first (section 6) whenever a migration changes or removes data.
4. Start the new backend. The host must wait for `/health` before sending traffic. If the container exits at once, read its log: the
   message names the unsafe setting.
5. Deploy the frontend.
6. Smoke test: `/health`, `/health/db`, sign in to the dashboard, open a visitor session from the widget on an allowed website,
   send one message.
7. Rollback: redeploy the previous image tag. Migrations are not rolled back automatically; if one must be undone, use its
   `downgrade` only after reading it and with a fresh backup.

## 6. Backups and restore

Automatic daily backups on the provider; a restore into a scratch database, timed and written down, BEFORE the first real merchant
(Phase 10 step 9). Backups hold customer data: restrict who can open them and delete scratch copies afterwards.

## 7. Scheduled jobs

| Job | Command (owner login) | How often |
|---|---|---|
| Retention clean-up | `python -m scripts.data_retention purge` | daily |

Where the host has no scheduler, run one extra worker from the same image, with the owner login:
`python -m scripts.data_retention purge --every-hours 24`.

## 8. Before the first real customer

`docs/PHASE10_DESIGN.md` section 7, steps 7 to 11. In short: monitoring and alerts, live sign-in, live checks on a real store, failure
drills, restore rehearsal, AI evaluation on the paid key, privacy notice and merchant terms checked by a lawyer.
