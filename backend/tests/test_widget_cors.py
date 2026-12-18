"""Phase 8, step 1 (task 8.2; D-083): the three public chat paths may be called from any website, nothing else may."""

import uuid
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from app.config import settings
from app.db import engine, get_db
from app.main import app
from app.projects import add_origin, create_project

SHOP = "https://widget-shop.example.test"
STRANGER = "https://some-other-site.example.test"


@pytest.fixture
def db() -> Iterator[Session]:
    connection = engine.connect()
    outer = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    try:
        yield session
    finally:
        session.close()
        outer.rollback()
        connection.close()


@pytest.fixture
def client(db) -> Iterator[TestClient]:
    app.dependency_overrides[get_db] = lambda: db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()


@pytest.fixture
def widget_id(db, monkeypatch) -> str:
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "session_signing_key", SecretStr("k" * 40))
    project = create_project(db, "Widget Shop")
    add_origin(db, project.id, SHOP)
    db.commit()
    return project.public_widget_id


def preflight(client, path, origin, method="POST", headers="content-type, x-widget-id, x-session-token"):
    return client.options(
        path, headers={"Origin": origin, "Access-Control-Request-Method": method, "Access-Control-Request-Headers": headers}
    )


@pytest.mark.parametrize("path", ["/api/session", "/api/chat", f"/api/conversations/{uuid.uuid4()}/messages"])
def test_the_public_chat_paths_answer_a_preflight_for_any_website(client, path):
    response = preflight(client, path, STRANGER)
    assert response.status_code == 204
    assert response.headers["access-control-allow-origin"] == STRANGER
    allowed = response.headers["access-control-allow-headers"].lower()
    assert "x-widget-id" in allowed and "x-session-token" in allowed and "content-type" in allowed
    assert "authorization" not in allowed  # the widget never sends dashboard credentials
    assert "access-control-allow-credentials" not in response.headers  # no cookies, ever


def test_a_session_can_be_started_from_an_allowed_website_and_the_page_can_read_the_answer(client, widget_id):
    response = client.post("/api/session", headers={"X-Widget-Id": widget_id, "Origin": SHOP})
    assert response.status_code == 201
    assert response.headers["access-control-allow-origin"] == SHOP
    assert response.json()["session_token"]


def test_a_refused_session_still_reaches_the_widget_so_it_can_explain(client, widget_id):
    response = client.post("/api/session", headers={"X-Widget-Id": widget_id, "Origin": STRANGER})
    assert response.status_code == 403  # the real protection: the project's own allowed-websites list
    assert response.headers["access-control-allow-origin"] == STRANGER


@pytest.mark.no_auto_session
def test_chat_without_a_session_token_is_refused_even_from_any_website(client):
    response = client.post("/api/chat", json={"message": "hi"}, headers={"Origin": STRANGER})
    assert response.status_code == 401
    assert response.headers["access-control-allow-origin"] == STRANGER


def test_no_origin_header_means_no_cors_headers(client, widget_id):
    response = client.post("/api/session", headers={"X-Widget-Id": widget_id})
    assert "access-control-allow-origin" not in response.headers


def test_dashboard_and_other_paths_stay_closed_to_other_websites(client):
    for path in ("/api/projects", "/api/me", f"/api/projects/{uuid.uuid4()}/conversations", "/health"):
        response = preflight(client, path, STRANGER, method="GET", headers="authorization")
        assert "access-control-allow-origin" not in response.headers, path
    own = preflight(client, "/api/projects", settings.cors_origins[0], method="GET", headers="authorization")
    assert own.headers["access-control-allow-origin"] == settings.cors_origins[0]


def test_only_one_allow_origin_header_is_sent(client, widget_id):
    response = client.post("/api/session", headers={"X-Widget-Id": widget_id, "Origin": settings.cors_origins[0]})
    assert response.headers.get_list("access-control-allow-origin") == [settings.cors_origins[0]]


def test_the_page_may_read_how_long_to_wait_after_a_429(client, widget_id):
    response = client.post("/api/session", headers={"X-Widget-Id": widget_id, "Origin": SHOP})
    assert "retry-after" in response.headers["access-control-expose-headers"].lower()
