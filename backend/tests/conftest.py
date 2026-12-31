"""Test-wide safety settings.

Your real `.env` may select a real AI (for example AI_PROVIDER=gemini) and hold a real key.
Tests must NEVER use them: that would send test traffic to a paid or privacy-sensitive
service and make results depend on your machine. Environment variables beat `.env` files,
so these lines force the safe fake AI for the whole test run. This file must not import
anything from `app`, because it has to run before the settings are read.
"""

import os

os.environ["AI_PROVIDER"] = "fake"
os.environ["OPENAI_API_KEY"] = ""
os.environ["OPENAI_MODEL"] = ""
os.environ["GEMINI_API_KEY"] = ""
os.environ["GEMINI_MODEL"] = ""
os.environ["GEMINI_KEY_IS_PAID"] = "false"
os.environ["ALLOW_FREE_AI_KEY_FOR_CUSTOMERS"] = "false"
os.environ["KNOWLEDGE_STORAGE"] = "local"  # tests never touch a real file store
os.environ["NEON_AUTH_URL"] = ""  # ... or a real sign-in project: the sign-in tests set their own throwaway values
os.environ["S3_ENDPOINT_URL"] = ""
os.environ["S3_REGION"] = ""
os.environ["S3_ACCESS_KEY_ID"] = ""
os.environ["S3_SECRET_ACCESS_KEY"] = ""
os.environ["CLIENT_IP_HEADER"] = ""
os.environ["AI_REASONING_EFFORT"] = ""
os.environ["TOKEN_ENCRYPTION_KEY"] = ""  # tests make their own throwaway keys
os.environ["COMMERCE_USE_REAL_STORE"] = "false"  # tests never use a real store connection
os.environ["KNOWLEDGE_USE_UPLOADED_DOCUMENTS"] = "false"  # tests never depend on documents in your development database
os.environ["PICTURE_SEARCH_ENABLED"] = "false"  # tests never start the background picture scan
os.environ["ENVIRONMENT"] = "development"
os.environ["ALLOW_DEV_USER_HEADER"] = "true"  # many tests name the dashboard user with X-Dev-User-Id (off by default)
os.environ["DATABASE_SET_ROLE"] = ""  # ordinary tests run as the owner login even when your .env makes development run as the limited role; test_row_level_security.py switches role itself
os.environ["SESSION_SIGNING_KEY"] = "test-only-signing-key-0123456789abcdef0123456789abcdef"  # a throwaway key, never a real one
os.environ["SESSION_LIFETIME_DAYS"] = "30"
# Rate limits (D-084) are off for ordinary tests, which send many messages from one visitor; tests/test_rate_limits.py turns them on.
for _name in ("MESSAGES_PER_SESSION_MINUTE", "MESSAGES_PER_SESSION_DAY", "MESSAGES_PER_PROJECT_DAY", "NEW_SESSIONS_PER_PROJECT_HOUR", "ORDER_FAILURES_PER_SESSION_HOUR", "ORDER_ATTEMPTS_PER_SESSION_HOUR", "ORDER_FAILURES_PER_PROJECT_HOUR", "SUPPORT_REQUESTS_PER_SESSION_HOUR", "NEW_SESSIONS_PER_ADDRESS_HOUR", "MESSAGES_PER_ADDRESS_DAY", "MESSAGES_PER_ADDRESS_MINUTE", "ORDER_FAILURES_PER_ADDRESS_HOUR", "AI_TOKENS_PER_PROJECT_DAY", "AI_TOKENS_TOTAL_DAY", "AI_COST_MICROS_TOTAL_DAY", "PROJECTS_PER_ACCOUNT", "AI_TOKENS_PER_ACCOUNT_DAY"):
    os.environ["LIMIT_" + _name] = "0"

import pytest  # noqa: E402  (after the environment lines on purpose)


def pytest_configure(config):
    config.addinivalue_line(
        "markers",
        "no_auto_session: the test sends chat requests WITHOUT the automatic visitor session (it tests sessions itself)",
    )


def _automatic_session_token(client) -> str | None:
    """A session token for the Default project, made like a browser would get one.

    One visitor per test (cached on the test's database session), so several test clients inside one test are the
    same browser. Imported inside the function because this file must not import `app` before the settings above.
    """
    from app.db import get_db
    from app.main import app
    from app.models import DEFAULT_PROJECT_ID
    from app.sessions import create_session

    override = app.dependency_overrides.get(get_db)
    if override is None:
        return None  # a test that talks to the real database must make its own session
    db = override()
    if getattr(db, "_visitor_token", None) is None:
        row, token = create_session(db, DEFAULT_PROJECT_ID, None)
        db.commit()  # like /api/session does: the chat endpoint rolls back its read-only work mid-request
        db._visitor_token, db._visitor_session_id = token, row.id
    client.visitor_session_id = db._visitor_session_id
    return db._visitor_token


@pytest.fixture(autouse=True)
def _chat_requests_carry_a_visitor_session(request, monkeypatch):
    """Chat endpoints need a session token (Phase 6). Most chat tests are about something else, so by default every
    test client behaves like one browser visitor of the Default project: it gets a session on its first chat request
    and sends the token afterwards. Tests of sessions themselves opt out with @pytest.mark.no_auto_session."""
    if request.node.get_closest_marker("no_auto_session"):
        return
    from fastapi.testclient import TestClient

    original = TestClient.request

    def request_with_session(self, method, url, **kwargs):
        if str(url).startswith(("/api/chat", "/api/conversations", "/api/attachments")):
            headers = dict(kwargs.get("headers") or {})
            if not any(name.lower() == "x-session-token" for name in headers):
                token = _automatic_session_token(self)
                if token:
                    headers["X-Session-Token"] = token
            kwargs["headers"] = headers
        return original(self, method, url, **kwargs)

    monkeypatch.setattr(TestClient, "request", request_with_session)
