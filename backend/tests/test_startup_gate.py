"""Phase 10, step 1 (docs/PHASE10_DESIGN.md 4.1): the backend refuses to start with unsafe settings outside development."""

import os
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from app.config import Settings
from app.startup_checks import UnsafeConfigurationError, database_problems, enforce, settings_problems

BACKEND = Path(__file__).resolve().parents[1]
SECRET_VALUES = ("sk-live-very-secret-api-key-value", "a-very-long-session-signing-secret-value-0123456789", "Sup3rSecretDbPassw0rd!")


def good(**changes) -> Settings:
    fields = dict(
        environment="production", postgres_password=SECRET_VALUES[2], token_encryption_key=Fernet.generate_key().decode(),
        session_signing_key=SECRET_VALUES[1], neon_auth_url="https://ep-test.neonauth.example.test/neondb/auth", cors_origins=["https://app.example.com"],
        ai_provider="gemini", gemini_api_key=SECRET_VALUES[0], gemini_model="gemini-test", gemini_key_is_paid=True,
        response_checks="enforce", log_format="json",
        limit_messages_per_session_minute=6, limit_messages_per_session_day=150, limit_messages_per_project_day=2000,
        limit_new_sessions_per_project_hour=120, limit_order_failures_per_session_hour=5, limit_order_attempts_per_session_hour=15,
        limit_order_failures_per_project_hour=100, limit_support_requests_per_session_hour=3,
        trusted_proxy_hops=1, limit_projects_per_account=3, limit_ai_tokens_per_account_day=5_000_000,
        knowledge_storage_is_durable=True, limit_ai_tokens_per_project_day=5_000_000, limit_ai_tokens_total_day=20_000_000, limit_new_sessions_per_address_hour=15, limit_messages_per_address_day=400,
    )
    fields.update(changes)
    return Settings(_env_file=None, **fields)


def test_good_production_settings_have_no_problems():
    assert settings_problems(good(), environ={}) == []
    enforce(good(), environ={})


def test_development_is_never_gated_even_with_nothing_set():
    enforce(Settings(_env_file=None, environment="development", postgres_password="x"), environ={})


@pytest.mark.parametrize("name", ["production", "staging", "prod", "Production", "", "test"])
def test_anything_but_development_is_gated(name):
    with pytest.raises(UnsafeConfigurationError):
        enforce(Settings(_env_file=None, environment=name, postgres_password="x"), environ={})


@pytest.mark.parametrize(
    "changes, word",
    [
        ({"token_encryption_key": None}, "TOKEN_ENCRYPTION_KEY"),
        ({"token_encryption_key": "not-a-fernet-key"}, "TOKEN_ENCRYPTION_KEY"),
        ({"session_signing_key": None}, "SESSION_SIGNING_KEY"),
        ({"session_signing_key": "short"}, "SESSION_SIGNING_KEY"),
        ({"postgres_password": "chatbot"}, "POSTGRES_PASSWORD"),
        ({"neon_auth_url": None}, "NEON_AUTH_URL"),
        ({"neon_auth_url": "http://ep.example.test/neondb/auth"}, "NEON_AUTH_URL"),
        ({"knowledge_storage": "s3"}, "S3_ENDPOINT_URL"),
        ({"knowledge_storage": "s3", "s3_endpoint_url": "https://s.example.test"}, "S3_ACCESS_KEY_ID"),
        ({"cors_origins": ["http://localhost:3000"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["https://localhost"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["http://app.example.com"]}, "CORS_ORIGINS"),
        ({"cors_origins": ["*"]}, "CORS_ORIGINS"),
        ({"cors_origins": []}, "CORS_ORIGINS"),
        ({"ai_provider": "fake"}, "AI_PROVIDER"),
        ({"gemini_key_is_paid": False}, "GEMINI_KEY_IS_PAID"),
        ({"gemini_api_key": None}, "GEMINI_API_KEY"),
        ({"gemini_model": None}, "GEMINI_API_KEY"),
        ({"ai_provider": "openai"}, "OPENAI_API_KEY"),
        ({"response_checks": "log"}, "RESPONSE_CHECKS"),
        ({"response_checks": "off"}, "RESPONSE_CHECKS"),
        ({"log_format": "text"}, "LOG_FORMAT"),
        ({"limit_messages_per_session_minute": 0}, "LIMIT_MESSAGES_PER_SESSION_MINUTE"),
        ({"limit_messages_per_project_day": 0}, "LIMIT_MESSAGES_PER_PROJECT_DAY"),
        ({"limit_new_sessions_per_project_hour": 0}, "LIMIT_NEW_SESSIONS_PER_PROJECT_HOUR"),
        ({"limit_order_failures_per_session_hour": 0}, "LIMIT_ORDER_FAILURES_PER_SESSION_HOUR"),
        ({"limit_support_requests_per_session_hour": 0}, "LIMIT_SUPPORT_REQUESTS_PER_SESSION_HOUR"),
        ({"limit_new_sessions_per_address_hour": 0}, "LIMIT_NEW_SESSIONS_PER_ADDRESS_HOUR"),
        ({"limit_messages_per_address_day": 0}, "LIMIT_MESSAGES_PER_ADDRESS_DAY"),
        ({"limit_ai_tokens_per_project_day": 0}, "LIMIT_AI_TOKENS_PER_PROJECT_DAY"),
        ({"limit_ai_tokens_total_day": 0}, "LIMIT_AI_TOKENS_TOTAL_DAY"),
        ({"knowledge_storage_is_durable": False}, "KNOWLEDGE_STORAGE_IS_DURABLE"),
    ],
)
def test_each_unsafe_setting_is_named(changes, word):
    problems = settings_problems(good(**changes), environ={})
    assert [p for p in problems if word in p], problems


@pytest.mark.parametrize("variable", ["LANGSMITH_TRACING", "LANGCHAIN_TRACING_V2", "LANGCHAIN_TRACING"])
@pytest.mark.parametrize("value", ["true", "TRUE", "1", "yes", " on "])
def test_third_party_tracing_blocks_start_up(variable, value):
    assert [p for p in settings_problems(good(), environ={variable: value}) if variable in p]
    assert settings_problems(good(), environ={variable: "false"}) == []


def test_the_message_names_problems_but_never_a_secret_value():
    bad = good(session_signing_key="short-but-secret-123", gemini_key_is_paid=False, cors_origins=["http://localhost:3000"])
    with pytest.raises(UnsafeConfigurationError) as raised:
        enforce(bad, environ={})
    text = str(raised.value)
    assert "SESSION_SIGNING_KEY" in text and "GEMINI_KEY_IS_PAID" in text
    for secret in (*SECRET_VALUES, "short-but-secret-123", bad.token_encryption_key.get_secret_value()):
        assert secret not in text


class Role:
    def __init__(self, row):
        self.row = row

    def execute(self, *_):
        return self

    def one_or_none(self):
        return self.row


@pytest.mark.parametrize("row, bad", [
    (SimpleNamespace(rolsuper=True, rolbypassrls=False, direct=True), True),
    (SimpleNamespace(rolsuper=False, rolbypassrls=True, direct=True), True),
    (None, True),
    (SimpleNamespace(rolsuper=False, rolbypassrls=False, direct=False), True),  # switched role after logging in as someone else
    (SimpleNamespace(rolsuper=False, rolbypassrls=False, direct=True), False),
])
def test_a_database_role_that_ignores_row_policies_blocks_start_up(row, bad):
    assert bool(database_problems(Role(row))) is bad


def test_the_development_database_role_is_reported_as_too_powerful():
    from app.db import engine

    with engine.connect() as connection:
        assert database_problems(connection)  # the local role is a superuser: production needs the limited role (step 2)
    with pytest.raises(UnsafeConfigurationError):
        with engine.connect() as connection:
            enforce(good(), connection, environ={})


# ---------------------------------------------------------------- the real entry point, in a fresh process


def run_app_import(env: dict[str, str]) -> subprocess.CompletedProcess:
    system = {name: os.environ[name] for name in ("SystemRoot",) if name in os.environ}  # Windows cannot open sockets without it
    clean = {**system, "PATH": os.environ["PATH"], "POSTGRES_PASSWORD": "x" * 20, "DATABASE_SET_ROLE": "", **env}  # blank beats a value in .env
    return subprocess.run(
        [sys.executable, "-c", "import app.main as m; print('DOCS=' + str(m.app.openapi_url))"],
        cwd=BACKEND, env=clean, capture_output=True, text=True, timeout=120,
    )


def test_the_real_application_will_not_start_in_production_with_default_settings():
    result = run_app_import({"ENVIRONMENT": "production", "TOKEN_ENCRYPTION_KEY": "", "NEON_AUTH_URL": ""})  # blank beats a value in a .env file
    assert result.returncode != 0 and "UnsafeConfigurationError" in result.stderr
    assert "TOKEN_ENCRYPTION_KEY" in result.stderr and "NEON_AUTH_URL" in result.stderr and "x" * 20 not in result.stderr


def test_the_real_application_starts_with_good_settings_and_hides_its_api_pages():
    env = {
        "ENVIRONMENT": "production", "POSTGRES_PASSWORD": SECRET_VALUES[2], "TOKEN_ENCRYPTION_KEY": Fernet.generate_key().decode(),
        "SESSION_SIGNING_KEY": SECRET_VALUES[1], "NEON_AUTH_URL": "https://ep-test.neonauth.example.test/neondb/auth", "CORS_ORIGINS": '["https://app.example.com"]',
        "AI_PROVIDER": "gemini", "GEMINI_API_KEY": SECRET_VALUES[0], "GEMINI_MODEL": "gemini-test", "GEMINI_KEY_IS_PAID": "true",
        "LOG_FORMAT": "json", "KNOWLEDGE_STORAGE_IS_DURABLE": "true", "TRUSTED_PROXY_HOPS": "1",
    }
    result = run_app_import(env)
    assert result.returncode == 0, result.stderr
    assert "DOCS=None" in result.stdout
    assert not [s for s in SECRET_VALUES if s in result.stdout + result.stderr]


def test_development_keeps_its_api_pages():
    result = run_app_import({"ENVIRONMENT": "development"})
    assert result.returncode == 0 and "DOCS=/openapi.json" in result.stdout


def test_a_settings_error_never_prints_the_values_it_was_given():
    from pydantic import ValidationError

    with pytest.raises(ValidationError) as raised:
        Settings(_env_file=None, postgres_password="pw-secret-value-123", session_lifetime_days="not-a-number-secret", gemini_api_key="key-secret-456")
    text = str(raised.value)
    assert "session_lifetime_days" in text and "not-a-number-secret" not in text and "pw-secret-value-123" not in text and "key-secret-456" not in text


def test_the_production_start_command_exits_at_once_with_unsafe_settings():
    """`python -m app.serve` must fail fast (exit 1, reasons by name) instead of leaving a crash-looping server."""
    system = {name: os.environ[name] for name in ("SystemRoot",) if name in os.environ}  # Windows cannot open sockets without it
    clean = {**system, "PATH": os.environ["PATH"], "POSTGRES_PASSWORD": "x" * 20, "ENVIRONMENT": "production", "TOKEN_ENCRYPTION_KEY": "", "CLERK_ISSUER": ""}
    result = subprocess.run([sys.executable, "-m", "app.serve"], cwd=BACKEND, env=clean, capture_output=True, text=True, timeout=60)
    assert result.returncode == 1 and "Refusing to start" in result.stderr
    assert "TOKEN_ENCRYPTION_KEY" in result.stderr and "x" * 20 not in result.stderr


def test_the_free_key_may_go_live_only_by_saying_so_plainly(caplog):
    settings = good(gemini_key_is_paid=False, allow_free_ai_key_for_customers=True)
    assert settings_problems(settings, environ={}) == []
    with caplog.at_level("WARNING"):
        enforce(settings, environ={})
    assert "free AI key" in caplog.text
    assert good(gemini_key_is_paid=False).gemini_key_may_be_used is False


def test_an_s3_bucket_replaces_the_durable_folder():
    settings = good(
        knowledge_storage="s3", s3_endpoint_url="https://br-test.storage.example.test", s3_region="us-east-2",
        s3_access_key_id="nak_live_test", s3_secret_access_key="nsk_live_test", knowledge_storage_is_durable=False,
    )
    assert settings_problems(settings, environ={}) == []
