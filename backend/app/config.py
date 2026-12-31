"""Application settings.

Settings are read from environment variables, or from `.env` files.
`.env` files are ignored by Git, so secrets are never committed.

Two files are read (the second one wins if a value appears in both):
  1. the project-root `.env`  (shared with docker-compose: POSTGRES_* values)
  2. `backend/.env`           (backend-only overrides)
"""

import re
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL

BACKEND_DIR = Path(__file__).resolve().parents[1]
ROOT_DIR = BACKEND_DIR.parent


class Settings(BaseSettings):
    app_name: str = "Central AI Commerce Assistant"
    environment: str = "development"
    # Lets a caller name a dashboard user with the X-Dev-User-Id header instead of signing in. Tests only: it is OFF by
    # default, and even when on it works only for a direct call from this computer in development (never through a tunnel).
    allow_dev_user_header: bool = False
    # Largest request body accepted anywhere except the knowledge upload (which has its own limit). 0 turns it off.
    max_request_body_bytes: int = Field(default=131_072, ge=0)

    # Origins (websites) allowed to call this API from a browser.
    # The dashboard runs on port 3000 during development.
    cors_origins: list[str] = ["http://localhost:3000"]

    # "text" is easier to read on a development console; "json" (one structured line per event, with the request id) is
    # required outside development by the start-up gate (app/startup_checks.py).
    log_format: Literal["text", "json"] = "text"

    # Database. The user, password and name match docker-compose.yml.
    postgres_user: str = "chatbot"
    postgres_password: str  # required: no default, so a missing password fails loudly
    postgres_db: str = "chatbot"
    postgres_host: str = "127.0.0.1"
    postgres_port: int = 5432
    # Development and tests only: after connecting, switch to this limited database role (`SET ROLE`), so Row-Level Security
    # applies even though the login is the owner. In production leave it unset and log in AS the limited role (the start-up
    # gate refuses a role switch and a superuser). Created by migration 0017 as `chatbot_app`.
    database_set_role: str | None = None

    # AI. "fake" gives canned replies (no network, no cost) and is the default.
    # "openai" calls the real OpenAI API and needs a key and a model name.
    ai_provider: Literal["fake", "openai", "gemini"] = "fake"
    # SecretStr hides the value if the settings are ever printed or logged.
    openai_api_key: SecretStr | None = None
    openai_model: str | None = None  # no default: the model is chosen with the project owner (D-010)
    # Gemini is reached through Google's OpenAI-compatible endpoint (D-045).
    gemini_api_key: SecretStr | None = None
    gemini_model: str | None = None
    # A FREE-tier Gemini key lets Google use prompts and responses to improve its products
    # and human reviewers may read them. Such a key may only be used in development, with
    # test data. Set this to true ONLY for a key from a billing-enabled Google Cloud project.
    gemini_key_is_paid: bool = False
    # Going live on the free key is the owner's explicit choice (D-096), recorded here rather than by claiming the key is paid.
    # It means Google may use and read what customers type. Remove it once the key is paid or the provider is OpenAI.
    allow_free_ai_key_for_customers: bool = False
    ai_timeout_seconds: float = 30.0
    # Thinking models (Gemini 3.x) spend part of this budget on hidden reasoning, so
    # 500 can be too small for them: raise it (for example 1500) together with
    # AI_REASONING_EFFORT=low.
    ai_max_output_tokens: int = 500
    # Optional: "minimal", "low", "medium" or "high". Leave unset for models that do not
    # support it.
    ai_reasoning_effort: Literal["minimal", "low", "medium", "high"] | None = None
    # Optional sampling settings (Scope V2 5.4). Unset means "the provider's own default", which is
    # what the project used until now. They are sent only when set AND the model accepts them
    # (app/ai/model_settings.py). A low temperature (for example 0.2) makes answers steadier; some
    # models, such as Gemini 3, work best at their default, so change one setting at a time and
    # re-run the evaluation (it prints the settings in its report).
    ai_temperature: float | None = Field(default=None, ge=0, le=2)
    ai_top_p: float | None = Field(default=None, gt=0, le=1)
    # Optional: what the model costs, in US dollars per million tokens (from the provider's price list). Only when BOTH
    # are set does each usage record get an estimated cost (plan task 3.15); prices are never guessed.
    ai_input_price_per_million_tokens: float | None = Field(default=None, ge=0)
    ai_output_price_per_million_tokens: float | None = Field(default=None, ge=0)

    # Key that seals store access tokens before they are saved in the database (Fernet).
    # Create one with: uv run python -m scripts.make_encryption_key --write
    # LOSING IT means saved store tokens can no longer be opened (they would have to be
    # entered again), so keep a backup of backend/.env somewhere private.
    token_encryption_key: SecretStr | None = None

    # Key that signs visitor session tokens (Phase 6, D-073): at least 32 characters, secret, never committed.
    # Create one with: uv run python -m scripts.make_session_key --write
    # Changing it signs every visitor out (they simply get a new session); it does NOT lose any data.
    session_signing_key: SecretStr | None = None
    # A visitor session ends after this many days WITHOUT use (each use pushes the end date forward).
    session_lifetime_days: int = Field(default=30, ge=1, le=365)

    # How long visitor data is kept before the clean-up (scripts/data_retention.py) removes it. 0 = keep forever. See app/retention.py.
    retention_conversation_days: int = Field(default=90, ge=0)
    retention_tool_record_days: int = Field(default=30, ge=0)
    retention_session_days: int = Field(default=30, ge=0)

    # Abuse and cost limits for the public chat (Phase 8, task 8.11, D-084). Counted from the database (the application keeps
    # no memory between requests). 0 turns a limit off. They answer 429 "slow down", never silently drop a message.
    limit_messages_per_session_minute: int = Field(default=6, ge=0)
    limit_messages_per_session_day: int = Field(default=150, ge=0)
    limit_messages_per_project_day: int = Field(default=2000, ge=0)  # caps what one website can spend on the AI per day
    # A visitor who keeps using abusive language (D-091) is paused: this many messages with a hidden word within the window pause
    # the chat for that visitor for the timeout. 0 strikes turns the pause off (words are still hidden).
    abuse_strikes: int = Field(default=3, ge=0, le=20)
    abuse_window_minutes: int = Field(default=10, ge=1)
    abuse_timeout_minutes: int = Field(default=5, ge=1)
    limit_new_sessions_per_project_hour: int = Field(default=120, ge=0)  # stops a script minting endless sessions
    # AI spend ceilings (Phase 10, step 4; D-088): tokens used in the last 24 hours, per project and for everything. When one is
    # reached the assistant answers 429 "try again later" instead of calling the AI. The defaults are placeholders until the owner
    # sets the monthly spend cap (owner question 10): set them from your price per million tokens. 0 = off.
    limit_ai_tokens_per_project_day: int = Field(default=5_000_000, ge=0)
    limit_ai_tokens_total_day: int = Field(default=20_000_000, ge=0)
    # Per dashboard account (security report R2), so one sign-up cannot use up what every project shares. 0 = off.
    limit_projects_per_account: int = Field(default=3, ge=0)
    limit_ai_tokens_per_account_day: int = Field(default=5_000_000, ge=0)  # across all projects the account created
    # The same for estimated cost in millionths of a US dollar (1_000_000 = $1); needs the AI price settings. Off by default.
    limit_ai_cost_micros_total_day: int = Field(default=0, ge=0)
    # Per network address (Phase 10, step 3): counted per project from a keyed hash of the address, never the address itself.
    # Generous on purpose: an office or a mobile network shares one address. 0 = off.
    limit_new_sessions_per_address_hour: int = Field(default=15, ge=0)
    limit_messages_per_address_day: int = Field(default=400, ge=0)
    # One address could open 15 sessions and send 6 a minute from each, using the shared AI quota in moments (D-101).
    limit_messages_per_address_minute: int = Field(default=20, ge=0)
    limit_documents_per_project: int = Field(default=50, ge=0)  # storage and embedding quota are shared by everyone (D-101)
    # How many proxies sit in front of the backend (they each append to X-Forwarded-For). 0 = ignore the header and use the
    # direct peer. A wrong value makes every visitor look like the proxy, or lets a caller choose their own address.
    trusted_proxy_hops: int = Field(default=0, ge=0, le=5)
    # A header the hosting platform's own edge ALWAYS overwrites with the visitor's address (on Render, which sits behind
    # Cloudflare: "cf-connecting-ip"). Used first when set. Never set it on a host that does not overwrite it: a caller could
    # then choose their own address and dodge the per-address limits.
    client_ip_header: str | None = None

    # Guessing limits for order lookups (Phase 9, D-085): a wrong order number or contact counts as a failed try. 0 = off.
    limit_order_failures_per_session_hour: int = Field(default=5, ge=0)
    limit_order_attempts_per_session_hour: int = Field(default=15, ge=0)
    # Returns (Phase 9): how many days after the order a return may still be requested. A per-project policy comes later;
    # until then this platform default applies and the assistant is told to point to the store's own written policy.
    return_window_days: int = Field(default=30, ge=1, le=365)
    # How long a proposed action waits for the customer's Confirm button, and how long a proven order stays proven.
    action_confirm_minutes: int = Field(default=10, ge=1, le=120)
    order_verified_minutes: int = Field(default=60, ge=1, le=1440)
    limit_support_requests_per_session_hour: int = Field(default=3, ge=0)
    # Below the project limit, so one address cannot block order lookup for all of a shop's customers (D-101).
    limit_order_failures_per_address_hour: int = Field(default=10, ge=0)
    limit_order_failures_per_project_hour: int = Field(default=100, ge=0)

    # Dashboard login with Neon Auth (decision D-097). NEON_AUTH_URL is the "Auth URL" from the Neon console
    # (https://<endpoint>.neonauth.<region>.aws.neon.tech/<database>/auth). The backend only VERIFIES the access tokens, with the
    # project's public keys, so it needs no secret; leave it empty and every dashboard request that sends a token is answered
    # 503 (fail closed).
    neon_auth_url: str | None = None
    # Sign-in providers that prove an email address is the person's own; only an account that uses nothing else can accept
    # an invitation by email.
    auth_trusted_email_providers: list[str] = ["google"]

    # Chat limits. They cap cost and abuse: a long message or a huge history means a
    # bigger (more expensive) AI request.
    max_message_chars: int = 2000  # NOTE: also used when the request schema is defined
    chat_history_limit: int = 20  # most recent messages sent to the AI as context
    # ...and at most this many characters of them (about 3,000 tokens), oldest dropped first (V2 5.6).
    chat_history_max_chars: int = Field(default=12000, ge=1000)

    # Tool limits (Phase 3). A tool must not run forever or flood the AI with data.
    tool_timeout_seconds: float = 10.0
    tool_max_arguments_chars: int = 4000  # arguments the AI sends to a tool
    tool_max_result_chars: int = 16000  # data a tool sends back to the AI
    # At most this many tools of ONE project run at once, so one slow store cannot tie up the workers every project
    # shares. 0 = no cap.
    tool_max_concurrent_per_project: int = Field(default=4, ge=0)
    # The longest one call to a store may take in total, however slowly the store drips its answer.
    store_total_timeout_seconds: float = Field(default=8.0, gt=0)

    # Shopify (Phase 4). The API version is part of every request URL, so it must look like
    # YYYY-MM. Exact stock numbers are hidden from customers unless a store allows them.
    shopify_api_version: str = "2026-10"
    shopify_connect_timeout_seconds: float = 3.0
    shopify_read_timeout_seconds: float = 5.0
    shopify_max_response_bytes: int = 2_000_000
    expose_exact_stock: bool = False
    # Use a project's connected store when it has one. Set to false to force the development
    # fake store (tests do this, so they never touch your real store connection).
    commerce_use_real_store: bool = True

    # Knowledge base documents (Phase 5). Limits keep one upload from using unbounded memory,
    # time or embedding cost. Chunks are small because policies and FAQs are short.
    knowledge_max_file_bytes: int = 10_000_000  # 10 MB per uploaded file
    knowledge_max_text_chars: int = 1_000_000  # extracted text per document (a zip bomb guard too)
    knowledge_max_pages: int = 200  # PDF pages
    # Embeddings (turning text into numbers for meaning-based search). Blank means "the default
    # for the chosen AI provider": gemini-embedding-001 for Gemini, text-embedding-3-small for OpenAI.
    # Both are asked for exactly 768 numbers (the database column size), D-057.
    knowledge_embedding_model: str | None = None
    knowledge_embedding_batch_size: int = 50  # pieces sent to the provider in one request
    knowledge_search_limit: int = 4  # most pieces handed to the AI for one question
    # Pieces less similar to the question than this are not returned (0 to 1). Measured on
    # 2026-12-02/03 with gemini-embedding-001 on two invented documents: relevant questions scored
    # 0.57 to 0.79, off-topic ones 0.45 to 0.64; at 0.60, 19 of 20 relevant questions were answered
    # and 2 of 10 off-topic ones leaked (D-057). Re-measure with real documents and when the
    # embedding model changes (scores are NOT comparable between models).
    # Lowered to 0.55 (D-098): just under the lowest relevant score measured, because short customer questions against real
    # documents were being missed. A project can set its own value in the dashboard.
    # Lowered to 0.45 (D-099), measured with 18 questions on invented shop documents: right pieces scored as low as 0.46 and
    # unrelated questions up to 0.53, so no cut-off separates the two. The AI is told to say so when the pieces do not answer.
    knowledge_min_similarity: float = 0.45
    # Where original uploaded files are kept: "local" is the folder below (Git-ignored: `uploads/`); "s3" is a PRIVATE bucket in
    # any S3-compatible store (Neon Object Storage now; Amazon S3 or another later), for hosts whose own disk does not survive
    # a restart. Both sit behind the same small interface (app/knowledge/storage.py).
    knowledge_storage: Literal["local", "s3"] = "local"
    knowledge_storage_bucket: str = "knowledge"
    s3_endpoint_url: str | None = None
    s3_region: str | None = None
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    knowledge_storage_dir: Path = BACKEND_DIR / "uploads" / "knowledge"
    # Say so when that folder is on storage that survives a restart or a new deployment (a mounted volume). A container's own disk
    # does not, and a lost original file is lost for good. Outside development the start-up gate refuses to run unless this is true.
    knowledge_storage_is_durable: bool = False
    # Serve a project's uploaded documents. Tests turn this off so they never depend on
    # whatever documents your development database holds.
    knowledge_use_uploaded_documents: bool = True
    knowledge_chunk_chars: int = 800  # target size of one searchable piece
    knowledge_chunk_overlap_chars: int = 100  # repeated from the previous piece, to keep context
    knowledge_max_chunks_per_document: int = 2000

    # Files a customer sends in the chat for the team to check (a bill, a photo of a fault): app/attachments.py. OFF until
    # migration 0021 is applied to the database. They go to the same file store as the knowledge documents.
    attachments_enabled: bool = False
    # Let the assistant read those files and answer about them (app/agent/file_reading.py). The file goes to the AI provider:
    # Google's FREE key may use it, people there may read it, and its terms say not to send personal information.
    attachments_ai_read: bool = False
    attachment_max_bytes: int = Field(default=5_000_000, ge=1)
    limit_attachments_per_session_day: int = Field(default=5, ge=0)
    limit_attachments_per_project_day: int = Field(default=100, ge=0)
    limit_attachment_bytes_per_project: int = Field(default=200_000_000, ge=0)  # everything kept at once; storage is not free

    # Searching products by how they look (app/pictures/). OFF until migration 0024 is applied to the database. When on, the
    # backend reads each connected Shopify store's product pictures with the AI: at start-up and then every few minutes while it
    # is awake, only the new or changed ones. The store's pictures and names go to the AI provider.
    picture_search_enabled: bool = False
    picture_scan_interval_minutes: int = Field(default=60, ge=5, le=10_080)
    # Most pictures read in 24 hours, for all stores together: the AI quota is shared with the chat.
    picture_scan_daily_limit: int = Field(default=100, ge=1)
    picture_scan_pause_seconds: float = Field(default=6.0, ge=0, le=300)  # between two pictures (free keys allow few a minute)
    picture_max_bytes: int = Field(default=3_000_000, ge=1)

    # Agent loop limits (Phase 3). They cap cost and stop a confused AI from looping.
    # A question that is plainly about a store rule is searched in the documents before the AI is asked: one AI call
    # instead of two (app/agent/presearch.py).
    knowledge_presearch: bool = True
    agent_max_tool_rounds: int = 4  # times the AI may ask for tools in one customer message
    agent_max_calls_per_round: int = 4  # tools it may request at once
    # Runtime response checks (Scope V2 section 8, plan 3.13). Before an answer is sent, its prices, currencies
    # and links are checked against the tool results and earlier answers (app/agent/grounding.py).
    # enforce = one corrective retry, then a safe fallback message; log = only record the problem;
    # off = no check. Keep "enforce" for real customers.
    response_checks: Literal["enforce", "log", "off"] = "enforce"

    model_config = SettingsConfigDict(
        env_file=(ROOT_DIR / ".env", BACKEND_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        # A settings error must never print the settings it was given: they include keys and passwords.
        hide_input_in_errors=True,
    )

    @field_validator(
        "openai_model",
        "gemini_model",
        "ai_reasoning_effort",
        "token_encryption_key",
        "session_signing_key",
        "client_ip_header",
        "neon_auth_url",
        "s3_endpoint_url",
        "s3_region",
        "s3_access_key_id",
        "s3_secret_access_key",
        "knowledge_embedding_model",
        "database_set_role",
        "ai_temperature",
        "ai_top_p",
        "ai_input_price_per_million_tokens",
        "ai_output_price_per_million_tokens",
        mode="before",
    )
    @classmethod
    def _blank_means_not_set(cls, value: object) -> object:
        """A line such as `AI_REASONING_EFFORT=` in a .env file means 'not set'."""
        if isinstance(value, str) and not value.strip():
            return None
        return value

    @field_validator("database_set_role")
    @classmethod
    def _role_name_is_plain(cls, value: str | None) -> str | None:
        """The role name is put into a SQL statement, so only a plain lower-case identifier is accepted."""
        if value is not None and not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value):
            raise ValueError("DATABASE_SET_ROLE must be a plain lower-case database role name")
        return value

    @property
    def gemini_key_may_be_used(self) -> bool:
        """A free-tier key is for test data only, unless the owner chose otherwise for the live site."""
        return self.environment == "development" or self.gemini_key_is_paid or self.allow_free_ai_key_for_customers

    @property
    def database_url(self) -> URL:
        """Build the connection URL safely (handles special characters in the password)."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password,
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )


settings = Settings()
