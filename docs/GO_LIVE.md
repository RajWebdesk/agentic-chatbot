# Going live on free services

A step-by-step guide for the owner. Everything here is real (no demo mode). Moving to paid services later changes settings,
not code: see the last section.

| Part | Service (free plan) |
|---|---|
| Database | Neon |
| Sign-in and uploaded documents | Supabase |
| Backend | Render |
| Dashboard and chat widget | Netlify |
| Keeping things awake | cron-job.org |
| AI | your free Gemini key |

**Type passwords and keys only into these services' own pages, or into the hidden prompts below.** Never into a chat, a file in
this repository or a screenshot. Keep them in a password manager.

## Know these limits before real shoppers

- **Gemini free key:** Google may use what shoppers type, and people there may read it. Its terms allow only the paid service
  for users in the EEA, Switzerland and the UK. It also has small request limits, so a busy day gets "busy, try again".
- **Render free** says it is not meant for production. It sleeps after 15 minutes without traffic (the ping in step 8 prevents
  that) and gives 750 hours a month per workspace, shared by all free services in it.
- **Neon free** has a monthly compute allowance. That is why nothing pings the database: if it were kept awake, the allowance
  would run out before the month ends.
- **Supabase free** can pause a project after a week with little database activity (step 8 helps, without a guarantee).
- **Netlify free** has a monthly credit allowance; each deployment uses some of it.
- **Backups:** free plans keep very little history. Do not treat them as your backup.

## 0. Before you start

The code must be on GitHub (commit and push): Render and Netlify build from there. Create the accounts below yourself.

## 1. Database (Neon)

1. Create a project. PostgreSQL **16**. Note the region; choose the Render region close to it later.
2. Press **Connect**, switch **Connection pooling off**, and copy the connection string (it starts with `postgresql://`).
3. On your computer, in the project folder:

   ```powershell
   cd backend
   ```

   ```powershell
   uv run python -m scripts.setup_live_database
   ```

   Paste the connection string (it stays hidden), type `yes`, then choose a new password of at least 16 characters for the
   application role `chatbot_app`. Save that password: Render asks for it.

## 2. Sign-in and file storage (Supabase)

1. Create a project.
2. **Settings > API Keys:** note the **publishable** key and the **secret** key. **Settings > Data API** (or the Connect button):
   note the **Project URL** (`https://xxxx.supabase.co`).
3. **Settings > JWT signing keys:** the current key must be an asymmetric one (ES256 or RS256). If it says it is the legacy
   shared secret (HS256), migrate and rotate it there, or nobody will be able to sign in.
4. **Storage > New bucket:** name `knowledge`, **Public bucket off**.
5. **SQL editor**, run once. It gives the ping in step 8 something harmless to read:

   ```sql
   create table public.keepalive (id int primary key);
   insert into public.keepalive values (1);
   alter table public.keepalive enable row level security;
   create policy "read the keepalive row" on public.keepalive for select to anon using (true);
   grant select on public.keepalive to anon;
   ```

## 3. "Continue with Google"

1. In Google Cloud Console create a project, set up the **OAuth consent screen** (External; only the basic email and profile
   scopes) and **publish** it, so people other than test users can sign in.
2. Create an **OAuth client ID** of type **Web application**. Authorised redirect URI:
   `https://xxxx.supabase.co/auth/v1/callback` (your Project URL plus `/auth/v1/callback`).
3. In Supabase, **Authentication > Sign In / Providers > Google:** switch it on and paste the client ID and client secret.
4. On the same page switch the **Email** provider off (this release signs in with Google only).
5. **Authentication > URL Configuration:** Site URL = your dashboard address (step 6), and add the redirect URL
   `https://your-site.netlify.app/auth/callback`.

## 4. Two secrets of your own

In the `backend` folder. Each command puts the value on your clipboard without showing it; paste it into your password manager
and, in step 5, into Render.

`TOKEN_ENCRYPTION_KEY` (losing it makes every saved store connection unreadable):

```powershell
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" | Set-Clipboard
```

`SESSION_SIGNING_KEY`:

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(48))" | Set-Clipboard
```

## 5. Backend (Render)

1. **New > Blueprint**, choose this repository. Render reads `render.yaml`.
2. Fill in the values it asks for:

| Setting | Value |
|---|---|
| `POSTGRES_HOST`, `POSTGRES_DB` | from the Neon connection string (the part after `@`, and the part after the last `/`) |
| `POSTGRES_PASSWORD` | the `chatbot_app` password from step 1 |
| `TOKEN_ENCRYPTION_KEY`, `SESSION_SIGNING_KEY` | from step 4 |
| `SUPABASE_URL`, `SUPABASE_PUBLISHABLE_KEY`, `SUPABASE_SECRET_KEY` | from step 2 |
| `CORS_ORIGINS` | your dashboard address as a list: `["https://your-site.netlify.app"]` (you can correct it after step 6) |
| `GEMINI_API_KEY` | your Gemini key |

3. When it is deployed, open `https://your-backend.onrender.com/health` and then `/health/db`. Both must say `ok`. If the
   service stops at once, its log names the setting that is wrong.

## 6. Dashboard (Netlify)

1. **Add new site > Import an existing project**, choose this repository. Netlify reads `netlify.toml`.
2. Before the first deployment add these environment variables (all public):

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_API_URL` | your Render address, with no `/` at the end |
| `NEXT_PUBLIC_SUPABASE_URL` | the Supabase Project URL |
| `NEXT_PUBLIC_SUPABASE_PUBLISHABLE_KEY` | the publishable key (**never** the secret key) |

3. Deploy. If the address differs from what you entered in step 3.5 or in `CORS_ORIGINS`, correct both.

## 7. First sign-in and your store

The live database starts empty.

1. Open `https://your-site.netlify.app/dashboard` and sign in with Google.
2. Create a project, add your shop's address under the allowed websites, connect the store, upload your documents again.
3. Copy the chat snippet from the dashboard into your Shopify theme, replacing the old tunnel one.
4. To invite a colleague, invite the email address of their Google account; they join when they sign in.

## 8. Keep it awake (cron-job.org)

| Job | Address | How often |
|---|---|---|
| Backend | `https://your-backend.onrender.com/health` (**not** `/health/db`) | every 10 minutes |
| Supabase | `https://xxxx.supabase.co/rest/v1/keepalive?select=id` with the request header `apikey: <publishable key>` | every 8 hours |

## 9. Daily clean-up of old visitor data

In GitHub: **Settings > Secrets and variables > Actions**. Add the secrets `LIVE_DB_HOST`, `LIVE_DB_NAME`, `LIVE_DB_OWNER`,
`LIVE_DB_OWNER_PASSWORD` (the **owner** from the Neon string, not `chatbot_app`) and the **variable** `LIVE_CLEANUP` = `on`.
Run it once by hand: **Actions > live clean-up > Run workflow**. GitHub stops scheduled jobs in a repository with no activity
for 60 days; switch it back on there if it does.

## 10. Check the live site

- `/health` and `/health/db` say `ok`; `/docs` says not found.
- Sign in, create a project, upload a document, delete it.
- On your shop: open the chat, ask about a product and about something in your documents, add to cart.
- The per-visitor limit: more than 15 new chat sessions within an hour from one network must be refused.

## Updating later

Push to `main`: Render deploys once the GitHub checks pass, Netlify builds by itself. If a release adds a database migration,
run step 1.3 again (press Enter at the password question) **before** pushing.

## Moving to paid services

| Change | What to do |
|---|---|
| Paid Gemini key | `GEMINI_API_KEY`, `GEMINI_KEY_IS_PAID=true`, remove `ALLOW_FREE_AI_KEY_FOR_CUSTOMERS` |
| GPT | `DEPLOYMENT.md`, "Changing to a paid GPT model" (documents must be uploaded again) |
| Render paid | change the plan; the keep-awake job is no longer needed |
| Neon paid, or another PostgreSQL with pgvector | change the `POSTGRES_*` settings (copy the data first) |
| Supabase paid | nothing to change |
| Facebook or other sign-in | switch it on in Supabase, then set `NEXT_PUBLIC_SIGN_IN_PROVIDERS` |
| Your own domain | point it at Netlify and Render; update `CORS_ORIGINS`, `NEXT_PUBLIC_API_URL`, Supabase URL Configuration and the shop snippet |

## Trying Google sign-in on your own computer

Put `SUPABASE_URL` and `SUPABASE_PUBLISHABLE_KEY` in `backend/.env`, and the two `NEXT_PUBLIC_SUPABASE_*` values in
`frontend/.env.local`; add `http://localhost:3000/auth/callback` to the Supabase redirect URLs; restart both. Projects made
earlier with the old sign-in belong to that old account, so they do not appear for the new one.
