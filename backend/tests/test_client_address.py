"""Phase 10, step 3: network-address limits that never store the address (app/client_address.py)."""

import uuid
from collections.abc import Iterator
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.ai.factory import get_ai_service
from app.ai.fake import FakeAIService
from app.client_address import client_address, client_hash, hash_address
from app.config import settings
from app.db import engine, get_db
from app.limits import BUSY_TODAY
from app.main import app
from app.models import VisitorSession
from app.projects import add_origin, create_project
from app.sessions import create_session
from test_rate_limits import add_old_messages, say

SHOP = "https://address-shop.example.test"


def request(peer: str | None = "10.0.0.9", forwarded: str | None = None) -> Request:
    headers = [(b"x-forwarded-for", forwarded.encode())] if forwarded is not None else []
    return Request({"type": "http", "headers": headers, "client": (peer, 1234) if peer else None})


# ---------------------------------------------------------------- reading the address


def test_the_platforms_own_header_is_used_first_and_only_when_it_is_named(monkeypatch):
    with_header = Request({"type": "http", "client": ("10.0.0.1", 1), "headers": [
        (b"cf-connecting-ip", b"198.51.100.9"), (b"x-forwarded-for", b"6.6.6.6, 172.68.0.1")]})
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    monkeypatch.setattr(settings, "client_ip_header", None)
    assert client_address(with_header) == "172.68.0.1"  # not named: the header is just caller text
    monkeypatch.setattr(settings, "client_ip_header", "cf-connecting-ip")
    assert client_address(with_header) == "198.51.100.9"
    assert client_address(request("10.0.0.1", forwarded="6.6.6.6, 203.0.113.5")) == "203.0.113.5"  # header missing


def test_without_trusted_proxies_the_forwarded_header_is_ignored(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hops", 0)
    assert client_address(request("203.0.113.7", forwarded="1.2.3.4")) == "203.0.113.7"


def test_with_one_proxy_the_last_forwarded_address_counts_not_the_ones_the_caller_typed(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    assert client_address(request("10.0.0.1", forwarded="6.6.6.6, 198.51.100.4")) == "198.51.100.4"


def test_with_two_proxies_the_second_from_the_right_counts(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hops", 2)
    assert client_address(request("10.0.0.1", forwarded="6.6.6.6, 198.51.100.4, 10.0.0.2")) == "198.51.100.4"


def test_a_missing_or_garbage_header_falls_back_to_the_peer_never_to_caller_text(monkeypatch):
    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    assert client_address(request("203.0.113.7")) == "203.0.113.7"
    assert client_address(request("203.0.113.7", forwarded="not-an-address")) == "203.0.113.7"
    monkeypatch.setattr(settings, "trusted_proxy_hops", 3)
    assert client_address(request("203.0.113.7", forwarded="1.1.1.1, 2.2.2.2")) == "203.0.113.7"


def test_no_peer_means_no_address():
    assert client_address(request(None)) is None
    assert client_hash(request(None)) is None


# ---------------------------------------------------------------- the hash


def test_the_hash_is_stable_one_way_and_keyed(monkeypatch):
    first = hash_address("203.0.113.7")
    assert first == hash_address("203.0.113.7") and first != hash_address("203.0.113.8")
    assert "203" not in first and len(first) == 32
    monkeypatch.setattr(settings, "session_signing_key", type(settings.session_signing_key)("another-key-0123456789abcdef0123456789abcdef"))
    assert hash_address("203.0.113.7") != first


def test_one_ipv6_network_is_one_visitor_and_a_mapped_ipv4_equals_the_ipv4():
    assert hash_address("2001:db8:1:2::1") == hash_address("2001:db8:1:2:ffff::9")
    assert hash_address("2001:db8:1:2::1") != hash_address("2001:db8:1:3::1")
    assert hash_address("::ffff:203.0.113.7") == hash_address("203.0.113.7")


def test_no_key_means_no_hash(monkeypatch):
    monkeypatch.setattr(settings, "session_signing_key", None)
    assert hash_address("203.0.113.7") is None


# ---------------------------------------------------------------- the limits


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
    app.dependency_overrides[get_ai_service] = lambda: FakeAIService()
    try:
        yield TestClient(app, client=("203.0.113.50", 5000))
    finally:
        app.dependency_overrides.clear()


@pytest.mark.no_auto_session
def test_one_address_cannot_open_endless_sessions_but_another_can(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_new_sessions_per_address_hour", 2)
    project = create_project(db, "Address Shop")
    add_origin(db, project.id, SHOP)
    db.commit()
    headers = {"X-Widget-Id": project.public_widget_id, "Origin": SHOP}
    for _ in range(2):
        assert client.post("/api/session", headers=headers).status_code == 201
    refused = client.post("/api/session", headers=headers)
    assert refused.status_code == 429 and refused.json()["detail"] == BUSY_TODAY
    rows = db.query(VisitorSession).filter(VisitorSession.project_id == project.id).all()
    assert len(rows) == 2 and all(r.client_hash == hash_address("203.0.113.50") for r in rows)
    other = TestClient(app, client=("203.0.113.51", 5000))
    assert other.post("/api/session", headers=headers).status_code == 201


@pytest.mark.no_auto_session
def test_the_address_itself_is_never_stored(client, db):
    project = create_project(db, "Private Shop")
    add_origin(db, project.id, SHOP)
    db.commit()
    assert client.post("/api/session", headers={"X-Widget-Id": project.public_widget_id, "Origin": SHOP}).status_code == 201
    stored = db.execute(text("SELECT row_to_json(v)::text FROM visitor_sessions v WHERE project_id = :p"), {"p": project.id}).scalar_one()
    assert "203.0.113.50" not in stored


@pytest.mark.no_auto_session
def test_one_address_cannot_flood_messages_through_many_sessions(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_address_day", 5)
    project = create_project(db, "Flood Shop")
    address = hash_address("203.0.113.50")
    first, _ = create_session(db, project.id, SHOP, address)
    second, token = create_session(db, project.id, SHOP, address)
    stranger, stranger_token = create_session(db, project.id, SHOP, hash_address("198.51.100.1"))
    db.commit()
    add_old_messages(db, project.id, first.id, 5, timedelta(hours=1))
    refused = say(client, {"X-Session-Token": token})
    assert refused.status_code == 429 and refused.json()["detail"] == BUSY_TODAY
    assert say(client, {"X-Session-Token": stranger_token}).status_code == 200


@pytest.mark.no_auto_session
def test_sessions_without_an_address_are_not_counted_together(client, db, monkeypatch):
    monkeypatch.setattr(settings, "limit_messages_per_address_day", 1)
    project = create_project(db, "Unknown Shop")
    one, token = create_session(db, project.id, SHOP, None)
    two, _ = create_session(db, project.id, SHOP, None)
    db.commit()
    add_old_messages(db, project.id, two.id, 5, timedelta(hours=1))
    assert say(client, {"X-Session-Token": token}).status_code == 200
