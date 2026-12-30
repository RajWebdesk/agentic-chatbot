# Going live on free services

A step-by-step guide for the owner. Everything here is real (no demo mode). Do the steps in order.

| Part | Service (free plan) |
|---|---|
| Database, sign-in, uploaded documents | Neon |
| Backend | Render |
| Dashboard and chat widget | Netlify |
| Keeping the backend awake | cron-job.org |
| AI | your free Gemini key |

**Type passwords and keys only into these services' own pages, or into the hidden prompts below.** Never into a chat, a file in
this repository or a screenshot. Keep them in a password manager.

## Know these limits before real shoppers

- **Gemini free key:** Google may use what shoppers type, and people there may read it. Its terms allow only the paid service
  for users in the EEA, Switzerland and the UK. It also has small request limits, so a busy day gets "busy, try again".
- **Render free** says it is not meant for production. It sleeps after 15 minutes without traffic (step 10 prevents that) and
  gives 750 hours a month per workspace, shared by all free services in it.
- **Neon free** has a monthly compute allowance and a monthly data-transfer allowance. Nothing pings the database: if it were
  kept awake, the compute allowance would run out before the month ends.
- **Netlify free** has a monthly credit allowance; each deployment uses some of it.
- **Backups:** free plans keep very little history. Do not treat them as your backup.

## 0. Before you start

The code must be on GitHub (commit and push): Render and Netlify build from there. Create the accounts yourself. Choose your
Netlify site name now; this guide writes `https://your-site.netlify.app`.

## 1. Neon project

1. Sign up at neon.com and create a **new project**.
2. Name: `agentic-chatbot`. Region: **AWS US East 2 (Ohio)**. File storage is not offered in every region (not in Oregon).
3. Postgres version **16** (under "Postgres database", if the form offers it).
4. Services: tick **Better Auth**, and **Object storage** if it is listed.

A project already made in another region cannot be moved: create a new one. Delete the old one only if nothing is in it.

## 2. Database

1. Press **Connect**, switch **Connection pooling off**, and copy the connection string. It starts with `postgresql://`, has the
   real password (not `****`) and has no `-pooler` in it. Save it as "Neon owner string".
2. In your password manager generate a second password, 24 letters and numbers: "Neon chatbot_app password".
3. On your computer:

   ```powershell
   cd "C:\Users\rajar\Documents\WebDesk\Agentic Chatbot\backend"
   ```

   ```powershell
   uv run python -m scripts.setup_live_database
   ```

   Paste the owner string (right-click; nothing shows) and press Enter, type `yes`, then enter the second password twice.
   Warnings saying `could not parse statement` are harmless. It must end with `Done`. If it prints a note about Neon Auth's
   accounts, switch Auth on (step 4) and run it again, pressing Enter at the password question.
4. Check in Neon's **SQL Editor**. Expected: `0022`, then `true`.

   ```sql
   select version_num from alembic_version;
   select has_column_privilege('chatbot_app', 'neon_auth.account', 'providerId', 'SELECT');
   ```

## 3. File storage

1. Open **Object storage** > **Create bucket**. Name `knowledge`, visibility **Private** (it cannot be changed later).
2. **Settings > Credentials > Create credential**, name `backend`, tick **storage:read** and **storage:write**. The secret is
   shown **once**: save the access key id (starts `nak_live_`) and the secret (starts `nsk_live_`).
3. **Connect > Storage** tab > **Parameters only**: note `AWS_ENDPOINT_URL_S3` (an `https://` address) and `AWS_REGION`.

## 4. Sign-in (Neon Auth)

1. Open your project's **Settings > Better Auth** (some screens call it **Auth**). Switch it on if it is not.
2. Under **Configuration**, copy the **Auth URL**. It ends in `/auth`.
3. In Google Cloud Console create a project, then set up **Google Auth Platform** (audience External; only the basic email
   and profile scopes). Under **Audience > Test users**, add the Google address of everyone who will use the dashboard (you and
   colleagues; shoppers never sign in). Only they can sign in, up to 100 people. **Publishing** the app, needed only to let
   anyone else sign in, asks for an app name, support email, home page and privacy policy page under **Branding**.
4. Create an **OAuth client ID** of type **Web application**. Authorised redirect URI: your Auth URL plus `/callback/google`,
   for example `https://ep-xxxx.neonauth.c-2.us-east-2.aws.neon.tech/neondb/auth/callback/google`.
5. Back in Neon, **OAuth providers:** Google may already be there with Neon's shared test keys. Remove it, then **add Google**
   with your client ID and secret.
6. **Switch off sign-up with email** (and sign-in with email, if there is a separate switch). This matters: otherwise someone can
   register another person's address with a password.
7. **Configuration > Domains:** add `https://your-site.netlify.app` (no `/` at the end).

## 5. Three secrets of your own

In the `backend` folder. Each command puts the value on your clipboard without showing it; paste it into your password manager.

`TOKEN_ENCRYPTION_KEY` (losing it makes every saved store connection unreadable):

```powershell
uv run python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())" | Set-Clipboard
```

`SESSION_SIGNING_KEY`:

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(48))" | Set-Clipboard
```

`NEON_AUTH_COOKIE_SECRET` (run the same command again for a different value):

```powershell
uv run python -c "import secrets; print(secrets.token_urlsafe(48))" | Set-Clipboard
```

## 6. Backend (Render)

1. **New > Blueprint**, choose this repository. Render reads `render.yaml` (region Ohio).
2. Fill in the values it asks for:

| Setting | Value |
|---|---|
| `POSTGRES_HOST` | from the Neon owner string: the part between `@` and the next `/` |
| `POSTGRES_DB` | `neondb` |
| `POSTGRES_PASSWORD` | the **chatbot_app** password, not the owner's |
| `TOKEN_ENCRYPTION_KEY`, `SESSION_SIGNING_KEY` | from step 5 |
| `NEON_AUTH_URL` | the Auth URL from step 4 |
| `S3_ENDPOINT_URL` | `AWS_ENDPOINT_URL_S3` from step 3 |
| `S3_ACCESS_KEY_ID`, `S3_SECRET_ACCESS_KEY` | the credential from step 3 |
| `CORS_ORIGINS` | your dashboard address as a list: `["https://your-site.netlify.app"]` |
| `GEMINI_API_KEY` | your Gemini key |

3. When it is deployed, open `https://your-backend.onrender.com/health` and then `/health/db`. Both must say `ok`. If the
   service stops at once, its log names the setting that is wrong.

## 7. Dashboard (Netlify)

1. **Add new site > Import an existing project**, choose this repository. Netlify reads `netlify.toml`. Set the site name.
2. Before the first deployment add these environment variables:

| Variable | Value |
|---|---|
| `NEXT_PUBLIC_API_URL` | your Render address, with no `/` at the end |
| `NEON_AUTH_BASE_URL` | the Auth URL from step 4 |
| `NEON_AUTH_COOKIE_SECRET` | the third secret from step 5 (mark it as secret) |

3. Deploy. If the address differs from the one you used in step 4.7 or in `CORS_ORIGINS`, correct both.

## 8. First sign-in and your store

The live database starts empty.

1. Open `https://your-site.netlify.app/dashboard` and sign in with Google.
2. Create a project, add your shop's address under the allowed websites, connect the store, upload your documents again.
3. Copy the chat snippet from the dashboard into your Shopify theme, replacing the old tunnel one.
4. To invite a colleague, invite the email address of their Google account; they join when they sign in.

## 9. Check the live site

- `/health` and `/health/db` say `ok`; `/docs` says not found.
- Sign in, create a project, upload a document, delete it.
- On your shop: open the chat, ask about a product and about something in your documents, add to cart.
- The per-visitor limit: more than 15 new chat sessions within an hour from one network must be refused.
- Email sign-up must be refused. Put your Auth URL and Netlify address in and run. The right answer is an **error saying that
  sign-up is not enabled** (an error about something else proves nothing). If it succeeds, go back to step 4.6 and delete the
  `check` user in Neon.

  ```powershell
  Invoke-WebRequest -UseBasicParsing -Method Post -Uri "YOUR-AUTH-URL/sign-up/email" -ContentType "application/json" `
    -Headers @{ Origin = "https://your-site.netlify.app" } `
    -Body '{"email":"check@example.com","password":"a-long-test-password-123","name":"check"}'
  ```

## 10. Keep the backend awake (cron-job.org)

One job: `https://your-backend.onrender.com/health` (**not** `/health/db`), every 10 minutes.

## 11. Daily clean-up of old visitor data

In GitHub: **Settings > Secrets and variables > Actions**. Add the secrets `LIVE_DB_HOST`, `LIVE_DB_NAME`, `LIVE_DB_OWNER`,
`LIVE_DB_OWNER_PASSWORD` (the **owner** from the Neon string, not `chatbot_app`) and the **variable** `LIVE_CLEANUP` = `on`.
If file uploads are on (section 12), also add `LIVE_S3_ENDPOINT_URL`, `LIVE_S3_ACCESS_KEY_ID` and `LIVE_S3_SECRET_ACCESS_KEY`
(the same three values as on Render), so that old files are removed with their conversations.
Run it once by hand: **Actions > live clean-up > Run workflow**. GitHub stops scheduled jobs in a repository with no activity
for 60 days; switch it back on there if it does.

## 12. File uploads in the chat

Customers can send a bill or a photo. **Do these in this order.**

1. Apply the database change (step 2.3 again, pressing Enter at the password question). It adds one table, `chat_attachments`.
2. Push the code to GitHub and wait until Render shows **Live**.
3. In Render: your service > **Environment** > **Add environment variable**: `ATTACHMENTS_ENABLED` = `true`. Save.
4. Add the three `LIVE_S3_*` secrets for the daily clean-up (section 11).
5. Optional, so that the assistant reads the file and answers about it: add `ATTACHMENTS_AI_READ` = `true` on Render.
   **Only with a paid AI key.** Google's terms for the free key say not to send personal information, people at Google may
   read what is sent, and the free key may not be used for visitors in the EU, UK or Switzerland
   (https://aistudio.google.com/docs/terms). Without it, files go straight to your team.
6. Open your website, press the paperclip in the chat and send a test picture. In the dashboard open **Requests** > **Read the chat**.

Files are kept in your private bucket, at most 5 MB each and 200 MB per project (`LIMIT_ATTACHMENT*` settings). There is **no
virus scan**: treat a customer's file like an email attachment. Tell your customers in your privacy policy that they can send
files and how long you keep them.

## 13. Signed-in Shopify customers

Shows in your dashboard which of your store's signed-in customers a chat belongs to. **Do these in this order.**
Shopify's screen names may differ slightly from the ones below.

1. Apply the database change (step 2.3 again, pressing Enter at the password question). It adds two tables,
   `shopify_identity` and `session_customers`.
2. Push the code to GitHub and wait until Render shows **Live**.
3. In Render: your service > **Environment** > **Add environment variable**: `SHOPIFY_IDENTITY_ENABLED` = `true`. Save.
4. In the askbott dashboard, open the project's **Store** section and copy the **App proxy address** under "Signed-in customers".
5. In Shopify's Dev Dashboard (https://dev.shopify.com/dashboard), open your app (or create one for this store):
   **Versions** > **Create a version**.
   - **App proxy**: subpath prefix `apps`, subpath `askbott`, proxy URL = the address you copied.
   - **Access scopes**: add `write_app_proxy`. Keep the ones already there.
6. Release the version, install the app on your store (or approve its new permissions), then copy its **client secret** from
   the app's **Settings** page.
7. Back in askbott: paste the client secret and press **Save secret**. Never paste it into a chat or an email.
8. Optional, for names and emails instead of a customer number: the app whose **Admin token** askbott already holds needs the
   `read_customers` scope and Shopify's **protected customer data** access for name and email. If Shopify gives you a new
   token, save it in askbott.
9. Test: sign in on your store as a test customer, open the chat and send a message. In the dashboard the chat shows
   **Signed in: ...**, and the Store section shows **Working**.

Add to your privacy policy that chats of signed-in customers are linked to their account for your support team.
To stop: **Switch off** in the Store section. The reference for Shopify's side is
https://shopify.dev/docs/apps/build/online-store/app-proxies.

## Updating later

Push to `main`: Render deploys once the GitHub checks pass, Netlify builds by itself. If a release adds a database migration,
run step 2.3 again (press Enter at the password question) **before** pushing.

## Moving to paid services

| Change | What to do |
|---|---|
| Paid Gemini key | `GEMINI_API_KEY`, `GEMINI_KEY_IS_PAID=true`, remove `ALLOW_FREE_AI_KEY_FOR_CUSTOMERS` |
| GPT | `DEPLOYMENT.md`, "Changing to a paid GPT model" (documents must be uploaded again) |
| Render paid | change the plan; the keep-awake job is no longer needed |
| Neon paid | change the plan in Neon; nothing else |
| Another PostgreSQL with pgvector | change the `POSTGRES_*` settings (copy the data first). Sign-in stays on Neon, but invitations then need its account table elsewhere: ask a developer |
| Amazon S3 or another file store | change the `S3_*` settings and copy the files |
| GitHub or other sign-in | switch it on in Neon Auth, then set `NEXT_PUBLIC_SIGN_IN_PROVIDERS` |
| Your own domain | point it at Netlify and Render; update `CORS_ORIGINS`, `NEXT_PUBLIC_API_URL`, Neon's trusted domains and the shop snippet |

## Trying Google sign-in on your own computer

Put `NEON_AUTH_URL` in `backend/.env`, and `NEON_AUTH_BASE_URL` and `NEON_AUTH_COOKIE_SECRET` in `frontend/.env.local`, then
restart both. Projects made earlier with the old sign-in belong to that old account, so they do not appear for the new one.
Invitations cannot be accepted this way (the local database has no Neon accounts table).
