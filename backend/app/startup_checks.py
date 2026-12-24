"""The production start-up gate (Phase 10, step 1; docs/PHASE10_DESIGN.md section 4.1).

Outside development (ENVIRONMENT is anything but "development": production, staging, a typo) the backend REFUSES TO START unless
its settings are safe for real customers. Each problem is reported by NAME ONLY: a value (a key, a password, an address) never
appears in the message or the log. Development keeps its conveniences untouched.

Why a gate and not scattered checks: every safe-by-default decision in the code ("the dev header is ignored", "a free AI key is
refused") already holds in production, but a missing or weak setting would otherwise show up as a failure at some later
request, on a customer. Here it shows up once, before the first request, in plain words.
"""

import logging
import os
from collections.abc import Mapping
from urllib.parse import urlparse

from sqlalchemy import text
from sqlalchemy.engine import Connection

from app.config import Settings

logger = logging.getLogger(__name__)

MIN_SECRET_CHARS = 32
MIN_DATABASE_PASSWORD_CHARS = 12
# Third-party tracing sends prompts and customer messages to another company: never on (standing rule; LangSmith).
TRACING_VARIABLES = ("LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING", "LANGSMITH_TRACING_V2")
_LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1", "0.0.0.0"}


class UnsafeConfigurationError(RuntimeError):
    """The backend must not start with these settings. The message lists setting NAMES only."""


def is_development(settings: Settings) -> bool:
    return settings.environment == "development"


def _secret_length(value) -> int:
    return len(value.get_secret_value()) if value is not None else 0


def _origin_problem(origin: str) -> bool:
    parsed = urlparse(origin)
    return parsed.scheme != "https" or not parsed.hostname or parsed.hostname in _LOCAL_HOSTS or "*" in origin


def settings_problems(settings: Settings, environ: Mapping[str, str] | None = None) -> list[str]:
    """Everything wrong with these settings for real customers, as short plain sentences. Empty means fine."""
    environ = os.environ if environ is None else environ
    problems: list[str] = []

    # --- secrets that must exist and be strong
    key = settings.token_encryption_key
    if key is None:
        problems.append("TOKEN_ENCRYPTION_KEY is not set (store tokens could not be saved or opened).")
    else:
        try:
            from app.security.crypto import TokenCipher

            TokenCipher(key.get_secret_value())
        except Exception:  # noqa: BLE001 - any failure means the key is unusable; the reason may echo the key
            problems.append("TOKEN_ENCRYPTION_KEY is not a valid key (create one with scripts.make_encryption_key).")
    if _secret_length(settings.session_signing_key) < MIN_SECRET_CHARS:
        problems.append(f"SESSION_SIGNING_KEY is not set or shorter than {MIN_SECRET_CHARS} characters.")
    if len(settings.postgres_password) < MIN_DATABASE_PASSWORD_CHARS:
        problems.append(f"POSTGRES_PASSWORD is shorter than {MIN_DATABASE_PASSWORD_CHARS} characters.")

    # --- login
    if not settings.neon_auth_url or not settings.neon_auth_url.startswith("https://"):
        problems.append("NEON_AUTH_URL is not set to an https address (the dashboard could not verify any sign-in).")

    # --- who may call the API from a browser
    if not settings.cors_origins or any(_origin_problem(o) for o in settings.cors_origins):
        problems.append("CORS_ORIGINS must list only https website addresses (no localhost, no '*').")

    # --- the AI
    if settings.ai_provider == "fake":
        problems.append("AI_PROVIDER is 'fake' (canned replies): choose a real provider.")
    elif settings.ai_provider == "gemini" and not (settings.gemini_key_is_paid or settings.allow_free_ai_key_for_customers):
        problems.append(
            "GEMINI_KEY_IS_PAID is not true: a free-tier key lets Google read customer messages (D-045). Use a paid key, "
            "or set ALLOW_FREE_AI_KEY_FOR_CUSTOMERS=true to accept that."
        )
    elif settings.ai_provider == "gemini" and (settings.gemini_api_key is None or not settings.gemini_model):
        problems.append("GEMINI_API_KEY or GEMINI_MODEL is not set.")
    elif settings.ai_provider == "openai" and (settings.openai_api_key is None or not settings.openai_model):
        problems.append("OPENAI_API_KEY or OPENAI_MODEL is not set.")
    if settings.response_checks != "enforce":
        problems.append("RESPONSE_CHECKS must be 'enforce' (the price and link checks protect customers).")
    for name in TRACING_VARIABLES:
        if str(environ.get(name, "")).strip().lower() in ("1", "true", "yes", "on"):
            problems.append(f"{name} is on: third-party tracing would send customer messages to another company.")

    # --- cost and abuse limits must stay on
    for name in (
        "limit_messages_per_session_minute", "limit_messages_per_session_day",
        "limit_messages_per_project_day", "limit_new_sessions_per_project_hour",
        "limit_order_failures_per_session_hour", "limit_order_attempts_per_session_hour",
        "limit_order_failures_per_project_hour", "limit_support_requests_per_session_hour",
        "limit_new_sessions_per_address_hour", "limit_messages_per_address_day",
        "limit_ai_tokens_per_project_day", "limit_ai_tokens_total_day",
        "limit_projects_per_account", "limit_ai_tokens_per_account_day",
    ):
        if getattr(settings, name) == 0:
            problems.append(f"{name.upper()} is 0 (switched off): the limit protects cost and customers.")

    # --- the visitor's address: outside development the platform's proxy is the public door
    if settings.trusted_proxy_hops < 1:
        problems.append("TRUSTED_PROXY_HOPS is 0: behind the hosting proxy every visitor would look like one address and share its limits (set the number of proxies, usually 1).")

    # --- uploaded files must live on durable storage
    if settings.knowledge_storage == "s3":
        if not (settings.s3_endpoint_url and settings.s3_endpoint_url.startswith("https://")):
            problems.append("S3_ENDPOINT_URL is not set to an https address (uploaded documents could not be saved).")
        if not (settings.s3_access_key_id and settings.s3_secret_access_key and settings.s3_region):
            problems.append("S3_REGION, S3_ACCESS_KEY_ID or S3_SECRET_ACCESS_KEY is not set (uploaded documents could not be saved).")
    elif not settings.knowledge_storage_is_durable:
        problems.append("KNOWLEDGE_STORAGE_IS_DURABLE is not true: uploaded documents would be lost when the container is replaced (mount a volume and set it, or use KNOWLEDGE_STORAGE=s3).")

    # --- logs
    if settings.log_format != "json":
        problems.append("LOG_FORMAT must be 'json' (one structured line per event, for the log service).")
    return problems


def database_problems(connection: Connection) -> list[str]:
    """The application's database role must not be able to ignore row policies (Row-Level Security, D-081)."""
    row = connection.execute(
        text("SELECT rolsuper, rolbypassrls, current_user = session_user AS direct FROM pg_roles WHERE rolname = current_user")
    ).one_or_none()
    problems = []
    if row is None or row.rolsuper or row.rolbypassrls:
        problems.append("The database role the application uses is a superuser or bypasses row policies: use the limited application role.")
    elif not row.direct:
        problems.append("The application switched database role after logging in (DATABASE_SET_ROLE): outside development it must log in AS the limited role.")
    return problems


def enforce(settings: Settings, connection: Connection | None = None, environ: Mapping[str, str] | None = None) -> None:
    """Raise UnsafeConfigurationError when the settings are unsafe outside development. A no-op in development."""
    if is_development(settings):
        return
    if settings.ai_provider == "gemini" and not settings.gemini_key_is_paid and settings.allow_free_ai_key_for_customers:
        logger.warning("the free AI key is serving real customers: Google may use and read what they type")
    problems = settings_problems(settings, environ)
    if connection is not None:
        problems += database_problems(connection)
    if problems:
        for problem in problems:
            logger.critical("unsafe configuration: %s", problem)
        raise UnsafeConfigurationError(
            f"Refusing to start in environment {settings.environment!r}: {len(problems)} problem(s). " + " ".join(problems)
        )
