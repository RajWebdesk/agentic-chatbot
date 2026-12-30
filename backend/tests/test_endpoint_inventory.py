"""Phase 10, step 3: every endpoint outside the project matrix is listed here with who may call it, and the rule is checked.

`test_dashboard_boundaries.py` covers everything under /api/projects/{project_id}. This file covers the rest, so no endpoint of
any kind can be added without someone deciding, in a test, who may call it (docs/ACCESS_REVIEW.md is the readable version).
"""

import uuid

import pytest
from fastapi.testclient import TestClient

from app.config import settings
from app.main import app

VISITOR = "visitor session token"
SIGNED_IN = "signed-in dashboard user"
WIDGET = "widget id plus an allowed website"
OPEN = "anyone (no data)"
DEV = "development only"
SHOPIFY = "Shopify, signed with the store app's secret"

EXPECTED = {
    ("POST", "/api/session"): WIDGET,
    ("GET", "/api/widget-config"): WIDGET,
    ("POST", "/api/chat"): VISITOR,
    ("POST", "/api/attachments"): VISITOR,
    ("POST", "/api/identity"): VISITOR,
    ("GET", "/api/shopify/proxy/{widget_id}/identity"): SHOPIFY,
    ("GET", "/api/conversations/{conversation_id}/messages"): VISITOR,
    ("POST", "/api/actions/{action_id}/confirm"): VISITOR,
    ("POST", "/api/actions/{action_id}/cancel"): VISITOR,
    ("GET", "/api/me"): SIGNED_IN,
    ("GET", "/api/projects"): SIGNED_IN,
    ("POST", "/api/projects"): SIGNED_IN,
    ("GET", "/health"): OPEN,
    ("GET", "/health/db"): OPEN,
    ("POST", "/dev/db-test"): DEV,
}


def other_routes() -> set[tuple[str, str]]:
    return {
        (method.upper(), path)
        for path, operations in app.openapi()["paths"].items()
        if not path.startswith("/api/projects/{project_id}")
        for method in operations
    }


def test_every_endpoint_outside_the_project_matrix_is_listed():
    assert other_routes() == set(EXPECTED), "an endpoint was added or removed: say who may call it in EXPECTED and docs/ACCESS_REVIEW.md"


@pytest.fixture
def client():
    return TestClient(app)


def concrete(path: str) -> str:
    return path.replace("{conversation_id}", str(uuid.uuid4())).replace("{action_id}", str(uuid.uuid4()))


@pytest.mark.no_auto_session
@pytest.mark.parametrize(("method", "path"), sorted(k for k, who in EXPECTED.items() if who == VISITOR))
def test_visitor_endpoints_refuse_a_missing_or_forged_token(client, method, path):
    for headers in ({}, {"X-Session-Token": "forged.token"}):
        response = client.request(method, concrete(path), headers=headers, json={"message": "hi"} if method == "POST" else None)
        assert response.status_code in (401, 403), (method, path, response.status_code)


@pytest.mark.parametrize(("method", "path"), sorted(k for k, who in EXPECTED.items() if who == SIGNED_IN))
def test_signed_in_endpoints_refuse_anonymous_callers(client, method, path):
    assert client.request(method, path, json={"name": "x"} if method == "POST" else None).status_code == 401
    # With sign-in not configured the backend refuses outright (503); once configured a bad token is a 401. Never a success.
    assert client.request(method, path, headers={"Authorization": "Bearer nonsense"}).status_code in (401, 503)


def test_the_session_endpoint_refuses_without_a_known_widget_and_website(client):
    assert client.post("/api/session").status_code == 403
    assert client.post("/api/session", headers={"X-Widget-Id": "nope", "Origin": "https://x.example.test"}).status_code == 403


def test_the_health_endpoints_reveal_no_secrets(client):
    body = client.get("/health").json()
    assert set(body) == {"status", "environment"}
    assert set(client.get("/health/db").json()) <= {"status", "pgvector"}


def test_the_development_endpoint_does_not_exist_outside_development(client, monkeypatch):
    monkeypatch.setattr(settings, "environment", "production")
    assert client.post("/dev/db-test").status_code == 404
